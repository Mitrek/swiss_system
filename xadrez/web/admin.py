"""Área administrativa (a mesma para o torneio real e para a demonstração)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect,
                   render_template, request, send_file, url_for)

from .. import dominio as D
from ..classificacao import NOMES_CRITERIOS
from ..persistencia.banco import Banco, ler_config
from ..servicos import Demonstracao, ErroRegra, Gerenciador
from . import visao


def _inteiro(valor, campo: str) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        raise ErroRegra(f"Valor inválido em “{campo}”.")


def criar_blueprint(nome: str, demo: bool) -> Blueprint:
    bp = Blueprint(nome, __name__)

    def banco() -> Banco:
        reg = current_app.registro
        return reg.demo() if demo else reg.atual()

    def ger() -> Gerenciador:
        return Demonstracao(banco()) if demo else Gerenciador(banco())

    def pagina(modelo: str, g: Gerenciador, f=None, **ctx):
        f = f or g.foto()
        t = f.torneio
        return render_template(
            modelo, demo=demo, f=f, cfg=f.config, t=t, rodada=t.rodada_atual,
            tela_publica="demo_publico.tela" if demo else "publico.tela",
            estado=visao.estado_geral(t), plano=g.situacao_plano(f),
            jogador=lambda i: visao.nome(t, i), **ctx)

    def ir(destino: str, **kw):
        return redirect(url_for(f".{destino}", **kw))

    # -- painel --------------------------------------------------------------------------
    @bp.get("/")
    def painel():
        g = ger()
        f = g.foto()
        t = f.torneio
        return pagina("painel.html", g, f,
                      lideres=g.classificacao(t)[:5] if t.rodadas else [],
                      concluidas=sum(1 for r in t.rodadas for p in r.partidas if p.resultado),
                      pendentes=t.rodada_atual.pendentes if t.rodadas else 0)

    @bp.get("/versao")
    def versao():
        f = ger().foto()
        return jsonify(versao=f.versao, previa=bool(f.previa))

    # -- participantes ---------------------------------------------------------------------
    @bp.route("/participantes", methods=["GET", "POST"])
    def participantes():
        if request.method == "POST":
            ger().adicionar_jogador(request.form.get("nome"), request.form.get("rating"))
            return ir("participantes")
        g = ger()
        f = g.foto()
        jogaram = {i for r in f.torneio.rodadas for i in r.participantes()}
        return pagina("participantes.html", g, f, jogaram=jogaram, jogadores=sorted(
            f.torneio.jogadores.values(),
            key=lambda j: (j.situacao != D.ATIVO, -j.rating, j.nome.casefold())))

    @bp.get("/participantes/<int:jid>")
    def participante(jid):
        g = ger()
        f = g.foto()
        if jid not in f.torneio.jogadores:
            abort(404)
        linha, posicao, eventos = visao.historico_jogador(f.torneio, jid)
        return pagina("participante.html", g, f, j=f.torneio.jogadores[jid], linha=linha,
                      posicao=posicao, eventos=eventos)

    @bp.post("/participantes/<int:jid>/editar")
    def editar_participante(jid):
        ger().editar_jogador(jid, request.form.get("nome"), request.form.get("rating"))
        return ir("participantes")

    @bp.post("/participantes/<int:jid>/situacao")
    def situacao_participante(jid):
        aviso = ger().mudar_situacao(jid, request.form.get("situacao"))
        if aviso:
            flash(aviso, "alerta")
        return ir("participantes")

    @bp.post("/participantes/<int:jid>/remover")
    def remover_participante(jid):
        ger().remover_jogador(jid)
        return ir("participantes")

    @bp.post("/participantes/importar")
    def importar_csv():
        arq = request.files.get("arquivo")
        if not arq or not arq.filename:
            raise ErroRegra("Escolha um arquivo CSV.")
        r = ger().importar_csv(arq.read())
        flash(f"{len(r['novos'])} participante(s) importado(s).", "ok")
        for x in r["ignorados"][:10]:
            flash(x, "alerta")
        return ir("participantes")

    # -- rodada ---------------------------------------------------------------------------
    @bp.get("/rodada")
    def rodada():
        g = ger()
        f = g.foto()
        t = f.torneio
        return pagina("rodada.html", g, f, pontos=t.pontos(),
                      previa=f.previa["resultado"] if f.previa else None,
                      sem_garantia=bool(f.previa and f.previa.get("sem_garantia")),
                      mesas=visao.mesas(t, t.rodada_atual) if t.rodadas else [],
                      podio=g.classificacao(t)[:3] if t.encerrado else [],
                      pode_gerar=len(t.rodadas) < t.total_rodadas and len(t.ativos) >= 2
                      and (not t.rodadas or t.rodada_atual.concluida))

    @bp.post("/rodada/previa")
    def gerar_previa():
        r = ger().gerar_previa()
        if not r.ok:
            for m in r.mensagens:
                flash(m, "erro")
            return ir("alternativas")
        return ir("rodada")

    @bp.post("/rodada/descartar")
    def descartar_previa():
        ger().descartar_previa()
        return ir("rodada")

    @bp.post("/rodada/confirmar")
    def confirmar_rodada():
        numero = _inteiro(request.form.get("numero"), "rodada")
        if ger().confirmar_rodada(_inteiro(request.form.get("versao"), "versão"), numero):
            flash(f"Rodada {numero} publicada.", "ok")
        return ir("rodada")

    @bp.post("/rodada/cancelar")
    def cancelar_rodada():
        n = _inteiro(request.form.get("numero"), "rodada")
        ger().cancelar_rodada(n, request.form.get("justificativa", ""))
        flash(f"Publicação da rodada {n} cancelada.", "alerta")
        return ir("rodada")

    @bp.route("/rodada/ajuste", methods=["GET", "POST"])
    def ajuste():
        g = ger()
        f = g.foto()
        t = f.torneio
        if t.rodadas and not t.rodada_atual.concluida:
            flash("Conclua a rodada atual antes de montar a próxima.", "alerta")
            return ir("rodada")
        if len(t.ativos) < 2 or len(t.rodadas) >= t.total_rodadas:
            return ir("rodada")
        ativos = sorted(t.ativos, key=lambda j: j.nome.casefold())
        codigo, justificativa = None, ""
        if request.method == "POST":
            fm = request.form
            mesas = [[_inteiro(a, "brancas"), _inteiro(b, "pretas")]
                     for a, b in zip(fm.getlist("brancas"), fm.getlist("pretas"))]
            folga = _inteiro(fm["folga"], "W.O.") if fm.get("folga") else None
            justificativa = fm.get("justificativa", "")
            try:
                g.previa_manual(mesas, folga, justificativa,
                                autorizar_repeticao="autorizar_repeticao" in fm,
                                autorizar_sem_garantia="autorizar_sem_garantia" in fm)
                return ir("rodada")
            except ErroRegra as exc:
                flash(str(exc), "erro")
                codigo = exc.codigo
        elif f.previa:
            r = f.previa["resultado"]["rodada"]
            mesas, folga = r["mesas"], r["folga"]
        else:
            ids = [j.id for j in ativos]
            mesas = [ids[2 * k:2 * k + 2] for k in range(len(ids) // 2)]
            folga = ids[-1] if len(ids) % 2 else None
        return pagina("ajuste.html", g, f, ativos=ativos, confrontos=mesas, folga=folga,
                      marcados=request.form, codigo=codigo, justificativa=justificativa,
                      ja=[list(p) for p in sorted(t.pares_proibidos())])

    @bp.get("/rodada/alternativas")
    def alternativas():
        g = ger()
        f = g.foto()
        t = f.torneio
        if len(t.ativos) < 2 or len(t.rodadas) >= t.total_rodadas:
            return ir("rodada")
        return pagina("alternativas.html", g, f, alt=g.alternativas())

    @bp.post("/rodada/flexibilizar")
    def flexibilizar():
        fm = request.form
        pares = []
        for p in fm.getlist("par"):
            a, _, b = p.partition("-")
            pares.append((_inteiro(a, "par"), _inteiro(b, "par")))
        total = _inteiro(fm["novo_total"], "rodadas") if fm.get("novo_total") else None
        ger().flexibilizar(fm.get("tipo"), fm.get("justificativa", ""), total, pares)
        flash("Decisão registrada no histórico.", "alerta")
        return ir("rodada")

    @bp.post("/partida/<int:pid>/resultado")
    def resultado(pid):
        d = request.get_json(silent=True)
        if not isinstance(d, dict) or not isinstance(d.get("revisao"), int):
            abort(400)
        return jsonify(ger().lancar_resultado(pid, d.get("resultado"), d["revisao"],
                                              d.get("decisao")))

    # -- consultas --------------------------------------------------------------------------
    @bp.get("/classificacao")
    def classificacao():
        g = ger()
        f = g.foto()
        return pagina("classificacao.html", g, f, linhas=g.classificacao(f.torneio))

    @bp.get("/historico")
    def historico():
        g = ger()
        f = g.foto()
        with g.banco.ler() as c:
            linhas = c.execute("SELECT * FROM auditoria ORDER BY id DESC LIMIT 300").fetchall()
        return pagina("historico.html", g, f, auditoria=visao.auditoria(linhas), rodadas=[
            (r, visao.mesas(f.torneio, r)) for r in reversed(f.torneio.rodadas)])

    # -- configurações e dados ---------------------------------------------------------------
    @bp.route("/configuracoes", methods=["GET", "POST"])
    def configuracoes():
        if request.method == "POST":
            fm = request.form
            ger().configurar(
                nome=fm.get("nome", "").strip(), data=fm.get("data", ""),
                horario=fm.get("horario", ""), encerramento=fm.get("encerramento", ""),
                ritmo=fm.get("ritmo", "").strip(),
                total_rodadas=_inteiro(fm.get("total_rodadas"), "rodadas"),
                politica_folga=fm.get("politica_folga"),
                criterios=[c for c in fm.getlist("criterio") if c])
            flash("Configurações salvas.", "ok")
            return ir("configuracoes")
        g = ger()
        torneios = []
        for p in [] if demo else current_app.registro.listar():
            with Banco(p).ler() as c:
                torneios.append((p.name, ler_config(c)["nome"], p == g.banco.caminho))
        return pagina("configuracoes.html", g, backups=g.banco.listar_backups()[:15],
                      torneios=torneios, criterios_disponiveis=list(NOMES_CRITERIOS))

    @bp.get("/exportar/<tipo>")
    def exportar(tipo):
        g = ger()
        base = g.banco.caminho.stem
        if tipo == "json":
            corpo = json.dumps(g.exportar_json(), ensure_ascii=False, indent=2)
            resp = Response(corpo, mimetype="application/json")
            arquivo = f"{base}.json"
        elif tipo in ("classificacao", "partidas", "jogadores"):
            resp = Response(g.exportar_csv(tipo), mimetype="text/csv; charset=utf-8")
            arquivo = f"{base}-{tipo}.csv"
        else:
            abort(404)
        resp.headers["Content-Disposition"] = f'attachment; filename="{arquivo}"'
        return resp

    @bp.post("/backup")
    def backup():
        ger().banco.backup("manual")
        flash("Backup criado.", "ok")
        return ir("configuracoes", _anchor="dados")

    def _backup_existente(arquivo: str) -> Path:
        p = next((p for p in banco().listar_backups() if p.name == arquivo), None)
        return p or abort(404)

    def _exigir_confirmacao():
        if request.form.get("confirmacao", "").strip().upper() != "RESTAURAR":
            raise ErroRegra("Para restaurar, digite RESTAURAR no campo de confirmação.")

    @bp.get("/backup/<arquivo>")
    def baixar_backup(arquivo):
        return send_file(_backup_existente(arquivo), as_attachment=True)

    @bp.post("/backup/<arquivo>/restaurar")
    def restaurar_backup(arquivo):
        _exigir_confirmacao()
        ger().restaurar(_backup_existente(arquivo))
        flash("Backup restaurado. O estado anterior também foi salvo.", "ok")
        return ir("painel")

    @bp.post("/backup/importar")
    def importar_backup():
        _exigir_confirmacao()
        arq = request.files.get("arquivo")
        if not arq or not arq.filename:
            raise ErroRegra("Escolha um arquivo de backup (.db).")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            destino = Path(d) / "importado.db"
            arq.save(destino)
            ger().restaurar(destino)
        flash("Backup importado. O estado anterior também foi salvo.", "ok")
        return ir("painel")

    if not demo:
        @bp.post("/torneios/novo")
        def novo_torneio():
            titulo = request.form.get("nome", "").strip()
            if not titulo:
                raise ErroRegra("Informe o nome do novo torneio.")
            current_app.registro.novo({"nome": titulo, "data": "", "horario": "",
                                       "encerramento": ""})
            flash("Novo torneio criado. O anterior continua guardado.", "ok")
            return ir("configuracoes")

        @bp.post("/torneios/abrir")
        def abrir_torneio():
            current_app.registro.abrir(request.form.get("arquivo", ""))
            flash("Torneio aberto.", "ok")
            return ir("painel")
    else:
        @bp.post("/reiniciar")
        def demo_reiniciar():
            ger().reiniciar()
            flash("Demonstração reiniciada com 12 jogadores fictícios.", "ok")
            return ir("painel")

        @bp.post("/resultados")
        def demo_resultados():
            ger().simular_resultados()
            return ir("rodada")

        @bp.post("/passo")
        def demo_passo():
            ger().simular_rodada()
            return ir("rodada")

        @bp.post("/tudo")
        def demo_tudo():
            ger().simular_tudo()
            return ir("classificacao")

    return bp
