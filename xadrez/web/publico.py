"""Área pública: somente leitura."""
from __future__ import annotations

from flask import Blueprint, abort, current_app, jsonify, render_template, request

from ..servicos import Gerenciador
from . import visao


def criar_blueprint_publico(nome: str, demo: bool) -> Blueprint:
    bp = Blueprint(nome, __name__)

    def gerenciador() -> Gerenciador:
        reg = current_app.registro
        return Gerenciador(reg.demo() if demo else reg.atual())

    @bp.get("/")
    def tela():
        return render_template("publico.html", bp=nome)

    @bp.get("/api/estado")
    def estado():
        g = gerenciador()
        f = g.foto()
        # o nome do arquivo distingue torneios diferentes com a mesma versão
        etag = f"{g.banco.caminho.stem}-{f.config['semente']}-{f.versao}"
        if request.if_none_match.contains(etag):
            return "", 304
        resp = jsonify(visao.publico(f))
        resp.set_etag(etag)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @bp.get("/api/rodada/<int:numero>")
    def rodada_anterior(numero):
        f = gerenciador().foto()
        if not 1 <= numero < len(f.torneio.rodadas):
            abort(404)
        resp = jsonify(visao.publico(f, numero))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return bp
