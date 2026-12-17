"""Museu interativo: rotas públicas do minigame, em /museu.

Sem senha. Toda escrita passa pelo CSRF global de `criar_app`. A sessão do visitante fica no
cookie assinado (`session["museu"]`); pontos e tempo vêm só do servidor.
"""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template, request, session

from ..museu.servico import ErroMuseu, Museu, normalizar_apelido


def criar_blueprint_museu() -> Blueprint:
    bp = Blueprint("museu", __name__)

    def museu() -> Museu:
        return current_app.museu

    def corpo() -> dict:
        dados = request.get_json(silent=True)
        if not isinstance(dados, dict):
            raise ErroMuseu("Pedido inválido.", 400, "pedido")
        return dados

    def responder(dados, status=200):
        resp = jsonify(dados)
        resp.status_code = status
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.errorhandler(ErroMuseu)
    def _erro(exc: ErroMuseu):
        if exc.status == 410:
            session.pop("museu", None)
        return responder({"erro": str(exc), "codigo": exc.codigo, **exc.extra}, exc.status)

    @bp.get("/")
    def tela():
        m = museu()
        return render_template("museu.html", disponivel=m.disponivel,
                               total=len(m.desafios), p=m.p)

    @bp.get("/api/ranking")
    def ranking():
        return responder({"ranking": museu().ranking()})

    @bp.get("/api/estado")
    def estado():
        e = museu().estado(session.get("museu"))
        if e is None:
            session.pop("museu", None)
        return responder({"estado": e})

    @bp.post("/api/iniciar")
    def iniciar():
        m = museu()
        apelido = normalizar_apelido(corpo().get("apelido"))
        if not m.limite_ip.permitir(request.remote_addr or "?"):
            raise ErroMuseu("Muitas partidas seguidas deste aparelho. Aguarde alguns minutos.",
                            429, "limite")
        sid = m.iniciar(apelido)
        session["museu"] = sid
        return responder({"estado": m.estado(sid)})

    @bp.post("/api/lance")
    def lance():
        d = corpo()
        return responder(museu().lance(session.get("museu"), d.get("fase"), d.get("passo"),
                                       d.get("uci")))

    @bp.post("/api/proximo")
    def proximo():
        return responder({"estado": museu().proximo(session.get("museu"), corpo().get("fase"))})

    @bp.post("/api/sair")
    def sair():
        """Volta à tela inicial: só esquece a partida neste aparelho."""
        session.pop("museu", None)
        return responder({"ok": True})

    return bp
