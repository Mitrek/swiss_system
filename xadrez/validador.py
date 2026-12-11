"""Validador INDEPENDENTE do gerador de emparceiramentos.

Propositalmente não importa nada de `xadrez.motor`: reimplementa as regras
obrigatórias a partir de estruturas simples, para que um defeito no gerador
não seja repetido aqui.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable


def _par(a, b):
    return tuple(sorted((a, b)))


def validar_rodada(ativos: Iterable[int], mesas, folga, proibidos=(),
                   ja_folgaram=None, folgou_por_ultimo=None,
                   politica_folga: str = "literal") -> list[str]:
    """Devolve a lista de violações (vazia = rodada válida)."""
    ativos = set(ativos)
    proibidos = {_par(*p) for p in proibidos}
    erros = []
    usados = Counter()
    for m in mesas:
        if len(m) != 2:
            erros.append(f"Mesa malformada: {m!r}")
            continue
        b, p = m
        if b == p:
            erros.append(f"Jogador {b} emparceirado contra si mesmo")
        usados[b] += 1
        usados[p] += 1
        if _par(b, p) in proibidos:
            erros.append(f"Confronto repetido: {b} x {p}")
    if folga is not None:
        usados[folga] += 1

    for i, n in usados.items():
        if i not in ativos:
            erros.append(f"Jogador {i} não está ativo")
        if n > 1:
            erros.append(f"Jogador {i} aparece {n} vezes na rodada")
    for i in sorted(ativos - set(usados)):
        erros.append(f"Jogador {i} ficou sem confronto")

    if len(ativos) % 2 and folga is None:
        erros.append("Número ímpar de jogadores sem W.O. administrativo")
    if len(ativos) % 2 == 0 and folga is not None:
        erros.append("W.O. administrativo com número par de jogadores")
    if folga is not None:
        if politica_folga == "max_um" and (ja_folgaram or {}).get(folga, 0) > 0:
            erros.append(f"Jogador {folga} já recebeu W.O. administrativo")
        if politica_folga == "nao_consecutivo" and folga == folgou_por_ultimo:
            erros.append(f"Jogador {folga} receberia W.O. administrativo consecutivo")
    return erros


def validar_sequencia(ativos, rodadas, proibidos=(), ja_folgaram=None,
                      folgou_por_ultimo=None, politica_folga="literal") -> list[str]:
    """Valida uma sequência de rodadas futuras (plano de contingência).

    `rodadas`: lista de {"mesas": [(a, b), ...], "folga": id | None}.
    """
    erros = []
    proibidos = {_par(*p) for p in proibidos}
    folgas = dict(ja_folgaram or {})
    ultimo = folgou_por_ultimo
    for k, r in enumerate(rodadas, 1):
        for e in validar_rodada(ativos, r["mesas"], r["folga"], proibidos,
                                folgas, ultimo, politica_folga):
            erros.append(f"Rodada {r.get('numero', f'+{k}')}: {e}")
        proibidos |= {_par(*m) for m in r["mesas"] if len(m) == 2}
        ultimo = r["folga"]
        if ultimo is not None:
            folgas[ultimo] = folgas.get(ultimo, 0) + 1
    return erros


_PONTOS = {"1-0": (2, 0), "1/2": (1, 1), "0-1": (0, 2),
           "WO-B": (2, 0), "WO-P": (0, 2), "WO-D": (0, 0)}


def auditar_torneio(torneio) -> list[str]:
    """Auditoria completa de um torneio (objeto com a forma de dominio.Torneio)."""
    erros = []
    vistos = Counter()
    pontos = Counter()
    folgas = Counter()
    for k, r in enumerate(torneio.rodadas, 1):
        if r.numero != k:
            erros.append(f"Rodada {r.numero} fora de sequência (esperada {k})")
        na_rodada = Counter()
        for p in r.partidas:
            na_rodada[p.brancas] += 1
            na_rodada[p.pretas] += 1
            vistos[_par(p.brancas, p.pretas)] += 1
            if p.resultado is None:
                if k < len(torneio.rodadas):
                    erros.append(f"Rodada {k} tem resultado pendente e já há rodada seguinte")
            elif p.resultado not in _PONTOS:
                erros.append(f"Resultado desconhecido: {p.resultado!r}")
            else:
                b, n = _PONTOS[p.resultado]
                pontos[p.brancas] += b
                pontos[p.pretas] += n
        if r.folga is not None:
            na_rodada[r.folga] += 1
            folgas[r.folga] += 1
            pontos[r.folga] += 2
        for i, n in na_rodada.items():
            if n > 1:
                erros.append(f"Rodada {k}: jogador {i} duplicado")
            if i not in torneio.jogadores:
                erros.append(f"Rodada {k}: jogador {i} inexistente")
    autorizados = Counter(_par(*x) for x in torneio.repeticoes_autorizadas)
    for p, n in vistos.items():
        if n > 1 + autorizados[p]:
            erros.append(f"Confronto {p[0]} x {p[1]} repetido sem autorização")
    calculados = torneio.pontos()
    for i in torneio.jogadores:
        if calculados[i] != pontos[i]:
            erros.append(f"Pontuação divergente do jogador {i}: "
                         f"{calculados[i]} != {pontos[i]}")
    return erros
