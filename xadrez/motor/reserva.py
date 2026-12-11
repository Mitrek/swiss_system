"""Solucionador reserva em Python puro (sem OR-Tools).

Busca em profundidade com retrocesso, sempre limitada por tempo. Serve a dois
propósitos: garantir continuidade se o CP-SAT falhar e conferir, nos testes, as
provas de inviabilidade por um método independente.
"""
from __future__ import annotations

import random
import time

from .modelos import Estado

ENCONTRADA = "ENCONTRADA"
IMPOSSIVEL = "IMPOSSIVEL"    # espaço de busca esgotado por completo
LIMITE = "LIMITE"            # tempo esgotado: não prova nada


class _Esgotou(Exception):
    pass


def resolver(estado: Estado, limite: float = 3.0, semente: int = 0) -> tuple[str, list[dict]]:
    """Sequência válida para todas as rodadas restantes."""
    prazo = time.monotonic() + limite
    fatia = 0.2
    tentativa = 0
    while True:
        agora = time.monotonic()
        if agora >= prazo:
            return LIMITE, []
        # 1ª tentativa: ordem por pontuação; as demais, embaralhadas. A fatia
        # cresce a cada volta, de modo que a busca completa acaba cabendo nela.
        rng = random.Random(semente + tentativa) if tentativa else None
        try:
            achou = _buscar(estado, min(prazo, agora + fatia), rng)
            return (ENCONTRADA, achou) if achou is not None else (IMPOSSIVEL, [])
        except _Esgotou:
            tentativa += 1
            fatia *= 1.5


def _buscar(estado: Estado, prazo: float, rng) -> list[dict] | None:
    jog = {j.id: j for j in estado.jogadores}
    ids = sorted(jog, key=lambda i: (-jog[i].pontos, -jog[i].rating, i))
    disponiveis = {i: {o for o in ids if o != i} for i in ids}
    for a, b in estado.proibidos:
        if a in jog and b in jog:
            disponiveis[a].discard(b)
            disponiveis[b].discard(a)
    folgas = {i: jog[i].folgas for i in ids}
    ultima = {i for i in ids if jog[i].folga_anterior}
    total = estado.restantes
    plano: list[dict] = []
    nos = 0

    def pode_folgar(i, anterior):
        if estado.politica_folga == "max_um":
            return folgas[i] == 0
        if estado.politica_folga == "nao_consecutivo":
            return i not in anterior
        return True

    def rodada(k, anterior):
        if k == total:
            return True
        if not estado.impar:
            return emparceirar(k, set(ids), [], None)
        candidatos = [i for i in ids if pode_folgar(i, anterior)]
        if rng:
            rng.shuffle(candidatos)
        else:
            candidatos.sort(key=lambda i: (len(jog[i].cores), -jog[i].pontos, -jog[i].rating))
        for i in candidatos:
            folgas[i] += 1
            if emparceirar(k, set(ids) - {i}, [], i):
                return True
            folgas[i] -= 1
        return False

    def emparceirar(k, livres, mesas, folga):
        nonlocal nos
        nos += 1
        if nos % 256 == 0 and time.monotonic() > prazo:
            raise _Esgotou
        if not livres:
            plano.append({"numero": estado.rodada + k,
                          "mesas": [list(m) for m in mesas], "folga": folga})
            if rodada(k + 1, {folga}):
                return True
            plano.pop()
            return False
        # jogador com menos opções primeiro
        a = min(livres, key=lambda i: (len(disponiveis[i] & livres), ids.index(i)))
        opcoes = list(disponiveis[a] & livres)
        if rng:
            rng.shuffle(opcoes)
        else:
            opcoes.sort(key=lambda o: (abs(jog[a].pontos - jog[o].pontos), ids.index(o)))
        for b in opcoes:
            disponiveis[a].discard(b)
            disponiveis[b].discard(a)
            mesas.append((a, b))
            if emparceirar(k, livres - {a, b}, mesas, folga):
                return True
            mesas.pop()
            disponiveis[a].add(b)
            disponiveis[b].add(a)
        return False

    return plano if rodada(0, ultima) else None
