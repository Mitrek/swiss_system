"""Aplicação Flask."""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for

from ..museu.servico import Museu
from ..persistencia.banco import ErroBanco
from ..persistencia.registro import Registro
from ..servicos import ErroRegra
from . import visao
from .admin import criar_blueprint
from .museu import criar_blueprint_museu
from .publico import criar_blueprint_publico

PASTA_PADRAO = Path(__file__).resolve().parents[2] / "instance"
LOCAIS = {"127.0.0.1", "::1"}


def criar_app(pasta: Path | str | None = None, **config) -> Flask:
    pasta = Path(pasta or os.environ.get("XADREZ_DADOS") or PASTA_PADRAO)
    registro = Registro(pasta)
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=registro.chave_sessao(), SESSION_COOKIE_NAME="torneio_xadrez",
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
        # telas alteradas valem sem reiniciar; evita HTML antigo com CSS e JS novos
        TEMPLATES_AUTO_RELOAD=True)
    app.config.update(config)
    app.registro = registro
    _configurar_log(app, pasta)
    # banco próprio: o museu nunca toca nos arquivos dos torneios
    app.museu = Museu(pasta / "museu.db", **({"arquivo": app.config["MUSEU_DESAFIOS"]}
                                             if "MUSEU_DESAFIOS" in app.config else {}))
    for problema in app.museu.problemas:
        app.logger.warning("Museu: desafio desativado (%s)", problema)

    app.jinja_env.filters.update(visao.FILTROS)
    # `csrf` precisa ser global: macros importadas não recebem o contexto da página
    app.jinja_env.globals.update(visao.GLOBAIS, csrf=_token)

    @app.before_request
    def _proteger():
        """Toda escrita exige token CSRF; toda a área administrativa exige senha."""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            recebido = request.headers.get("X-CSRF") or request.form.get("csrf", "")
            esperado = session.get("csrf", "")
            if not esperado or not hmac.compare_digest(recebido.encode(), esperado.encode()):
                return _recusar("Sua sessão expirou. Recarregue a página e tente de novo.", 400)
        if request.blueprint in ("admin", "demo_admin") and not session.get("admin"):
            if request.method != "GET" or _quer_json():
                return _recusar("Entre novamente na área administrativa.", 401)
            destino = "entrar" if registro.tem_senha else "primeiro_acesso"
            return redirect(url_for(destino, proximo=request.full_path.rstrip("?")))

    @app.after_request
    def _cabecalhos(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; "
                                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                "form-action 'self'; base-uri 'none'")
        if request.blueprint in ("admin", "demo_admin"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # -- acesso ------------------------------------------------------------------------
    @app.route("/primeiro-acesso", methods=["GET", "POST"])
    def primeiro_acesso():
        if registro.tem_senha:
            return redirect(url_for("entrar"))
        if request.remote_addr not in LOCAIS:
            return render_template("erro.html", titulo="Configuração inicial", mensagem=(
                "A senha administrativa deve ser criada no próprio computador que executa "
                "o sistema.")), 403
        if request.method == "POST":
            senha = request.form.get("senha", "")
            if len(senha) < 4:
                flash("Use ao menos 4 caracteres.", "erro")
            elif senha != request.form.get("repetir"):
                flash("As senhas não coincidem.", "erro")
            else:
                registro.definir_senha(senha)
                _autenticar()
                return redirect(url_for("admin.painel"))
        return render_template("entrar.html", primeiro=True)

    @app.route("/entrar", methods=["GET", "POST"])
    def entrar():
        if not registro.tem_senha:
            return redirect(url_for("primeiro_acesso"))
        proximo = request.values.get("proximo", "")
        if not proximo.startswith("/") or proximo.startswith(("//", "/\\")):
            proximo = url_for("admin.painel")
        if request.method == "POST":
            if registro.conferir_senha(request.form.get("senha", "")):
                _autenticar()
                return redirect(proximo)
            time.sleep(app.config.get("ATRASO_SENHA", 1.0))     # freia tentativas em série
            flash("Senha incorreta.", "erro")
        return render_template("entrar.html", primeiro=False, proximo=proximo)

    @app.post("/sair")
    def sair():
        session.clear()
        return redirect(url_for("publico.tela"))

    # -- erros --------------------------------------------------------------------------
    @app.errorhandler(ErroRegra)
    @app.errorhandler(ErroBanco)
    def _erro_regra(exc):
        if _quer_json():
            return jsonify(erro=str(exc), codigo=getattr(exc, "codigo", "regra"),
                           **getattr(exc, "extra", {})), 409
        flash(str(exc), "erro")
        return redirect(_voltar())

    @app.errorhandler(400)
    def _invalido(_):
        return _recusar("Pedido inválido.", 400)

    @app.errorhandler(404)
    def _nao_encontrado(_):
        return _recusar("Página não encontrada.", 404)

    @app.errorhandler(405)
    def _metodo(_):
        return _recusar("Operação não permitida.", 405)

    @app.errorhandler(413)
    def _grande(_):
        return _recusar("Arquivo grande demais (máximo de 20 MB).", 413)

    @app.errorhandler(500)
    def _interno(exc):
        app.logger.error("Erro em %s %s", request.method, request.path,
                         exc_info=getattr(exc, "original_exception", None) or exc)
        return _recusar("Ocorreu um erro interno. Nenhum dado foi perdido: volte à página "
                        "anterior e tente de novo.", 500)

    app.register_blueprint(criar_blueprint("admin", demo=False), url_prefix="/admin")
    app.register_blueprint(criar_blueprint("demo_admin", demo=True), url_prefix="/demo/admin")
    app.register_blueprint(criar_blueprint_publico("publico", demo=False))
    app.register_blueprint(criar_blueprint_publico("demo_publico", demo=True),
                           url_prefix="/demo")
    app.register_blueprint(criar_blueprint_museu(), url_prefix="/museu")
    return app


def _token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def _autenticar() -> None:
    session.clear()
    session["admin"] = True
    _token()


def _quer_json() -> bool:
    return request.is_json or request.headers.get("Accept", "").startswith("application/json")


def _recusar(mensagem: str, status: int):
    if _quer_json():
        return jsonify(erro=mensagem, codigo="http"), status
    return render_template("erro.html", titulo="Aviso", mensagem=mensagem), status


def _voltar() -> str:
    """Volta para a página de origem, somente se for deste site."""
    ref = request.referrer or ""
    if ref.startswith(request.host_url):
        return ref
    return url_for("admin.painel")


def _configurar_log(app: Flask, pasta: Path) -> None:
    if app.config.get("TESTING"):
        return
    (pasta / "logs").mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(pasta / "logs" / "erros.log", maxBytes=1_000_000, backupCount=3,
                            encoding="utf-8")
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    app.logger.addHandler(h)
