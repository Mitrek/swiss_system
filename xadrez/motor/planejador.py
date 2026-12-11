"""Orquestra a geração de uma rodada com garantia de continuidade.

Invariante: todo resultado com `rodada` preenchida traz em `plano` uma sequência
VALIDADA de confrontos para todas as rodadas seguintes.
"""
from __future__ import annotations

import time
import traceback
from dataclasses import replace

from .. import validador
from ..dominio import par
from . import modelos as M
from .contingencia import avisos_folga, ordenar_mesas, plano_valido, recorrer, validar
from .modelos import Estado, Resultado

try:
    from . import solver
except Exception as exc:              # OR-Tools ausente ou quebrado
    solver = None
    ERRO_IMPORTACAO = f"OR-Tools indisponível: {exc}"
else:
    ERRO_IMPORTACAO = ""

LIMITE_PADRAO = 8.0


def gerar(estado: Estado, limite: float = LIMITE_PADRAO, trabalhadores: int = 1) -> Resultado:
    """Gera a rodada `estado.rodada` e o plano das seguintes. Nunca lança exceção."""
    inicio = time.monotonic()
    try:
        r = _gerar(estado, limite, trabalhadores)
    except Exception:
        r = recorrer(estado, M.ERRO, ["Erro interno no otimizador:\n"
                                          + traceback.format_exc(limit=4)], limite)
    r.tempo = round(time.monotonic() - inicio, 4)
    return r


def _gerar(estado: Estado, limite: float, trab: int) -> Resultado:
    problema = _inviabilidade_trivial(estado)
    if problema:
        return Resultado(M.INVIAVEL, mensagens=[problema])
    if solver is None:
        return recorrer(estado, M.ERRO, [ERRO_IMPORTACAO], limite)

    plano_ok = plano_valido(estado)
    dica = estado.plano if plano_ok else None
    prazo = time.monotonic() + limite

    # 1) Caminho rápido: ótimo da rodada isolada + extensão até o fim. Se a extensão
    #    existir, o ótimo da relaxação é também o ótimo do problema completo.
    s = solver.otimizar(estado, 1, limite * 0.4, trab, dica[:1] if dica else None)
    if s.ok:
        ext = solver.estender(estado, s.rodadas[0], max(limite * 0.3, 0.001), trab,
                              dica[1:] if dica else None)
        if ext.ok:
            return _aceitar(estado, ext.rodadas, s, conjunto=False)

    # 2) Modelo conjunto: rodada atual + todas as futuras.
    impossivel = s.status == solver.IMPOSSIVEL
    if not impossivel:
        resto = prazo - time.monotonic()
        s = solver.otimizar(estado, estado.restantes, max(resto, 0.001), trab, dica)
        if s.ok:
            return _aceitar(estado, s.rodadas, s, conjunto=True)
        impossivel = s.status == solver.IMPOSSIVEL

    if impossivel:
        if plano_ok:     # contradição: existe plano válido em mãos
            return recorrer(estado, M.ERRO, [
                "O otimizador declarou inviável um problema que tem plano válido."], limite)
        return Resultado(M.INVIAVEL, mensagens=[
            "Está provado que não existe sequência de confrontos, sem repetição, "
            f"para as {estado.restantes} rodada(s) restante(s) com os jogadores atuais."])
    return recorrer(estado, M.TEMPO_ESGOTADO, [
        "O otimizador atingiu o tempo limite sem encontrar nova solução."], limite)


def _inviabilidade_trivial(estado: Estado) -> str | None:
    n, r = len(estado.jogadores), estado.restantes
    if r < 1:
        return "Todas as rodadas já foram emparceiradas."
    if n < 2:
        return "São necessários ao menos dois jogadores ativos."
    maximo = n - 1 if n % 2 == 0 else n
    if r > maximo:
        return (f"Com {n} jogadores ativos cabem no máximo {maximo} rodadas sem "
                f"repetição; faltam {r}.")
    proibidos = {par(*p) for p in estado.proibidos}
    for j in estado.jogadores:
        livres = sum(1 for o in estado.jogadores
                     if o.id != j.id and par(o.id, j.id) not in proibidos)
        if not livres and n % 2 == 0:
            return f"O jogador {j.id} já enfrentou todos os demais jogadores ativos."
    return None


def _aceitar(estado: Estado, rodadas: list[dict], s, conjunto: bool) -> Resultado:
    erros = validar(estado, rodadas)
    if erros:
        raise RuntimeError("Validador independente rejeitou a solução: " + "; ".join(erros))
    otima = s.status == solver.ENCONTRADA
    atual = dict(rodadas[0], mesas=ordenar_mesas(estado, rodadas[0]["mesas"]))
    return Resultado(M.OTIMA if otima else M.VALIDA, M.ORIGEM_SOLVER, atual,
                     rodadas[1:], s.etapas, avisos_folga(estado, atual["folga"]),
                     conjunto=conjunto)


def verificar_manual(estado: Estado, rodada: dict, limite: float = LIMITE_PADRAO,
                     trabalhadores: int = 1) -> Resultado:
    """Valida um ajuste manual e procura o plano das rodadas seguintes.

    Com erros obrigatórios ou inviabilidade futura, devolve `rodada=None`.
    """
    inicio = time.monotonic()
    anterior = next((j.id for j in estado.jogadores if j.folga_anterior), None)
    erros = validador.validar_rodada(
        [j.id for j in estado.jogadores], rodada["mesas"], rodada["folga"],
        estado.proibidos, {j.id: j.folgas for j in estado.jogadores}, anterior,
        estado.politica_folga)
    if erros:
        return Resultado(M.ERRO, M.ORIGEM_MANUAL, mensagens=erros)
    r = {"numero": estado.rodada, "mesas": [list(m) for m in rodada["mesas"]],
         "folga": rodada["folga"]}
    if estado.restantes <= 1:
        res = Resultado(M.VALIDA, M.ORIGEM_MANUAL, r, [])
    else:
        seguinte = _apos(estado, r)
        seguinte.plano = [x for x in estado.plano[1:]]
        f = planejar(seguinte, limite, trabalhadores)
        if f.ok:
            res = Resultado(M.VALIDA, M.ORIGEM_MANUAL, r, [f.rodada] + f.plano,
                            mensagens=avisos_folga(estado, r["folga"]))
        else:
            res = Resultado(f.situacao, M.ORIGEM_MANUAL, mensagens=[
                "Com este ajuste não foi possível garantir as rodadas seguintes."] + f.mensagens)
    res.tempo = round(time.monotonic() - inicio, 4)
    return res


def _apos(estado: Estado, rodada: dict) -> Estado:
    """Estado hipotético após a rodada (sem presumir resultados)."""
    jogadores = [replace(j, folgas=j.folgas + (j.id == rodada["folga"]),
                         folga_anterior=j.id == rodada["folga"])
                 for j in estado.jogadores]
    return replace(estado, rodada=estado.rodada + 1, jogadores=jogadores, plano=[],
                   proibidos=list(estado.proibidos) + [par(*m) for m in rodada["mesas"]])


def planejar(estado: Estado, limite: float = LIMITE_PADRAO, trabalhadores: int = 1) -> Resultado:
    """Só viabilidade: plano para todas as rodadas restantes (a 1ª em `rodada`)."""
    inicio = time.monotonic()
    try:
        r = _planejar(estado, limite, trabalhadores)
    except Exception:
        r = recorrer(estado, M.ERRO, [traceback.format_exc(limit=4)], limite)
    r.tempo = round(time.monotonic() - inicio, 4)
    return r


def _planejar(estado: Estado, limite: float, trab: int) -> Resultado:
    if estado.restantes < 1:
        return Resultado(M.OTIMA, M.ORIGEM_SOLVER, {"numero": estado.rodada, "mesas": [],
                                                    "folga": None})
    problema = _inviabilidade_trivial(estado)
    if problema:
        return Resultado(M.INVIAVEL, mensagens=[problema])
    if plano_valido(estado):
        return Resultado(M.VALIDA, M.ORIGEM_PLANO, estado.plano[0], estado.plano[1:])
    if solver is None:
        return recorrer(estado, M.ERRO, [ERRO_IMPORTACAO], limite)
    s = solver.viavel(estado, estado.restantes, limite, trab)
    if s.ok:
        erros = validar(estado, s.rodadas)
        if erros:
            raise RuntimeError("; ".join(erros))
        return Resultado(M.VALIDA, M.ORIGEM_SOLVER, s.rodadas[0], s.rodadas[1:])
    if s.status == solver.IMPOSSIVEL:
        return Resultado(M.INVIAVEL, mensagens=[
            f"Não há sequência sem repetição para as {estado.restantes} rodada(s) restante(s)."])
    return recorrer(estado, M.TEMPO_ESGOTADO, ["Tempo limite atingido."], limite)


def alternativas(estado: Estado, pares_wo=(), limite: float = 12.0,
                 trabalhadores: int = 1) -> dict:
    """Opções para o organizador quando não há solução. Não aplica nada."""
    if solver is None:
        return {"erro": ERRO_IMPORTACAO}
    fatia = limite / 4
    saida: dict = {}

    prazo = time.monotonic() + fatia
    for n in range(estado.restantes - 1, 0, -1):
        resto = prazo - time.monotonic()
        if resto <= 0:
            break
        s = solver.viavel(estado, n, resto, trabalhadores)
        if s.ok:
            saida["rodadas_possiveis"] = n
            saida["novo_total"] = estado.rodada - 1 + n
            break
        if s.status == solver.DESCONHECIDO:
            saida["rodadas_inconclusivo"] = True
    else:
        saida["rodadas_possiveis"] = 0

    if estado.impar and estado.politica_folga != "literal":
        s = solver.viavel(estado, estado.restantes, fatia, trabalhadores, politica="literal")
        saida["relaxar_wo"] = s.status if not s.ok else "VIAVEL"

    wo = {par(*p) for p in pares_wo}
    if wo:
        e2 = replace(estado, proibidos=[p for p in estado.proibidos if par(*p) not in wo])
        s = solver.viavel(e2, e2.restantes, fatia, trabalhadores)
        saida["liberar_pares_wo"] = "VIAVEL" if s.ok else s.status

    s = solver.minimizar_repeticoes(estado, fatia, trabalhadores)
    if s.ok:
        vistos = {par(*p) for p in estado.proibidos}
        repetidos = []
        for r in s.rodadas:
            for m in r["mesas"]:
                p = par(*m)
                if p in vistos:
                    repetidos.append({"rodada": r["numero"], "par": list(p)})
                vistos.add(p)
        saida["repeticoes"] = repetidos
        saida["repeticoes_minimo_provado"] = s.status == solver.ENCONTRADA
    return saida
