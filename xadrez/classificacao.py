"""Classificação e critérios de desempate.

Segue o FIDE Handbook C.07 (vigente desde 01/03/2026) no que se refere a confronto
direto (art. 6) e a rodadas não disputadas (art. 16). Todos os valores em
meios-pontos inteiros. Ver docs/ALGORITMO.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import groupby

from .dominio import (PONTOS, PONTOS_FOLGA, RESULTADOS_JOGADOS, WO_BRANCAS,
                      WO_DUPLO, WO_PRETAS, Torneio, sorteio)

# Categorias de rodada não disputada (art. 16.2)
FOLGA, WO_GANHO, AUSENCIA, WO_PERDIDO, AUSENCIA_FINAL = 1, 2, 3, 4, 5

NOMES_CRITERIOS = {
    "confronto_direto": "Confronto direto",
    "buchholz_corte": "Buchholz com corte do pior resultado",
    "buchholz": "Buchholz total",
    "vitorias": "Vitórias em partidas disputadas",
    "vitorias_pretas": "Vitórias de pretas em partidas disputadas",
}


@dataclass
class _Evento:
    """O que aconteceu com um jogador em uma rodada."""
    rodada: int
    pontos: int
    adversario: int | None = None
    cor: str | None = None
    jogada: bool = False
    categoria: int | None = None    # None quando a partida foi disputada

    @property
    def voluntaria(self) -> bool:   # VUR, art. 16.1.2
        return self.categoria in (AUSENCIA, WO_PERDIDO, AUSENCIA_FINAL)


@dataclass
class Linha:
    id: int
    pontos: int = 0
    buchholz: int = 0
    buchholz_corte: int = 0
    vitorias: int = 0
    vitorias_pretas: int = 0
    empates: int = 0
    derrotas: int = 0
    brancas: int = 0
    pretas: int = 0
    folgas: int = 0
    wo_ganhos: int = 0
    wo_perdidos: int = 0
    posicao: int = 0
    sorteio: int = 0
    definido_por: str = "pontos"    # critério que separou do jogador acima
    eventos: list[_Evento] = field(default_factory=list, repr=False)


def _eventos(t: Torneio) -> dict[int, list[_Evento]]:
    ev: dict[int, list[_Evento]] = {i: [] for i in t.jogadores}
    for r in t.rodadas:
        presentes = r.participantes()
        for p in r.partidas:
            if not p.resultado:
                continue
            pb, pp = PONTOS[p.resultado]
            jogada = p.resultado in RESULTADOS_JOGADOS
            for eu, outro, cor, pts in ((p.brancas, p.pretas, "B", pb),
                                        (p.pretas, p.brancas, "P", pp)):
                e = _Evento(r.numero, pts, outro, cor, jogada)
                if not jogada:
                    ganhou = ((p.resultado == WO_BRANCAS and cor == "B")
                              or (p.resultado == WO_PRETAS and cor == "P"))
                    e.categoria = WO_GANHO if ganhou else WO_PERDIDO
                ev[eu].append(e)
        if r.folga is not None:
            ev[r.folga].append(_Evento(r.numero, PONTOS_FOLGA, categoria=FOLGA))
        for i in t.jogadores:
            if i not in presentes:
                ev[i].append(_Evento(r.numero, 0, categoria=AUSENCIA))
    # Ausência seguida somente de rodadas voluntariamente não disputadas, ou na
    # última rodada: categoria 5 (vale empate para o Buchholz dos adversários).
    for lista in ev.values():
        for e in reversed(lista):
            if not e.voluntaria:
                break
            if e.categoria == AUSENCIA:
                e.categoria = AUSENCIA_FINAL
    return ev


def calcular(t: Torneio) -> list[Linha]:
    """Classificação completa, da 1ª à última posição."""
    ev = _eventos(t)
    linhas = {i: Linha(i, eventos=e, sorteio=sorteio(t.semente, "classificacao", i))
              for i, e in ev.items()}
    for ln in linhas.values():
        for e in ln.eventos:
            ln.pontos += e.pontos
            if e.jogada:
                ln.brancas += e.cor == "B"
                ln.pretas += e.cor == "P"
                ln.vitorias += e.pontos == 2
                ln.vitorias_pretas += e.pontos == 2 and e.cor == "P"
                ln.empates += e.pontos == 1
                ln.derrotas += e.pontos == 0
            ln.folgas += e.categoria == FOLGA
            ln.wo_ganhos += e.categoria == WO_GANHO
            ln.wo_perdidos += e.categoria == WO_PERDIDO

    # Art. 16.3: pontuação ajustada, usada no desempate dos adversários.
    ajustada = {i: sum(1 if e.categoria == AUSENCIA_FINAL else e.pontos
                       for e in ln.eventos) for i, ln in linhas.items()}
    for ln in linhas.values():
        contrib = []
        for e in ln.eventos:
            if e.jogada:
                valor = ajustada[e.adversario]
            elif e.categoria in (WO_GANHO, WO_PERDIDO):      # art. 16.4.1
                valor = min(ln.pontos, ajustada[e.adversario])
            else:                                            # art. 16.4.2
                valor = min(ln.pontos, t.total_rodadas)
            contrib.append((valor, e.voluntaria))
        ln.buchholz = sum(v for v, _ in contrib)
        ln.buchholz_corte = ln.buchholz
        if contrib:
            # Art. 16.5: havendo rodada voluntariamente não disputada, corta-se a
            # menor contribuição dentre elas; caso contrário, a menor de todas.
            vur = [v for v, voluntaria in contrib if voluntaria]
            ln.buchholz_corte -= min(vur) if vur else min(v for v, _ in contrib)

    return _ordenar(t, linhas)


def _ordenar(t: Torneio, linhas: dict[int, Linha]) -> list[Linha]:
    grupos: list[list[int]] = []
    for _, g in groupby(sorted(linhas, key=lambda i: -linhas[i].pontos),
                        key=lambda i: linhas[i].pontos):
        grupos.append(list(g))

    for criterio in t.criterios:
        novos = []
        for g in grupos:
            if len(g) == 1:
                novos.append(g)
                continue
            if criterio == "confronto_direto":
                partes = confronto_direto(t, g)
            else:
                def chave(i, c=criterio):
                    return -getattr(linhas[i], c)
                partes = [list(x) for _, x in groupby(sorted(g, key=chave), key=chave)]
            for k, parte in enumerate(partes):
                if k:
                    linhas[parte[0]].definido_por = criterio
                novos.append(parte)
        grupos = novos

    ordem: list[Linha] = []
    for g in grupos:
        g.sort(key=lambda i: linhas[i].sorteio)
        for k, i in enumerate(g):
            if k:
                linhas[i].definido_por = "sorteio"
            ordem.append(linhas[i])
    for k, ln in enumerate(ordem, 1):
        ln.posicao = k
    return ordem


def confronto_direto(t: Torneio, grupo: list[int]) -> list[list[int]]:
    """Separa um grupo empatado pelo confronto direto (FIDE C.07, art. 6).

    Devolve subgrupos em ordem; subgrupo com mais de um jogador continua empatado.
    Partidas decididas por W.O. não contam (6.1.1); confrontos repetidos entram
    pela média (6.1.2) — daí as frações exatas em vez de ponto flutuante.
    """
    from fractions import Fraction
    grupo = sorted(grupo)
    if len(grupo) < 2:
        return [grupo]
    membros = set(grupo)
    jogos: dict[tuple[int, int], list[int]] = {}
    for r in t.rodadas:
        for p in r.partidas:
            if (p.resultado in RESULTADOS_JOGADOS
                    and p.brancas in membros and p.pretas in membros):
                b, n = PONTOS[p.resultado]
                jogos.setdefault((p.brancas, p.pretas), []).append(b)
                jogos.setdefault((p.pretas, p.brancas), []).append(n)
    placar = {i: sum((Fraction(sum(v), len(v)) for (a, _), v in jogos.items() if a == i),
                     Fraction(0)) for i in grupo}
    faltam = {i: sum(1 for o in grupo if o != i and (i, o) not in jogos) for i in grupo}

    if not any(faltam.values()):                      # 6.2: todos se enfrentaram
        def chave(i):
            return -placar[i]
        partes = [list(x) for _, x in groupby(sorted(grupo, key=chave), key=chave)]
        if len(partes) == 1:
            return partes
        return [sub for parte in partes for sub in confronto_direto(t, parte)]

    # 6.3: faltam confrontos; só se classifica quem lidera em qualquer hipótese.
    restantes, garantidos = list(grupo), []
    while len(restantes) > 1:
        lider = next((i for i in restantes
                      if all(placar[i] > placar[o] + 2 * faltam[o]
                             for o in restantes if o != i)), None)
        if lider is None:
            break
        garantidos.append([lider])
        restantes.remove(lider)
    if not garantidos:
        return [grupo]
    return garantidos + confronto_direto(t, restantes)
