"""Segunda implementação, ingênua e independente, da classificação.

Existe só para conferir `classificacao.py` nos testes e simulações: não importa
nada de lá. Confronto direto incompleto é resolvido por força bruta.
"""
from __future__ import annotations

from itertools import product

_PTS = {"1-0": (2, 0), "1/2": (1, 1), "0-1": (0, 2),
        "WO-B": (2, 0), "WO-P": (0, 2), "WO-D": (0, 0)}
_JOGADAS = ("1-0", "1/2", "0-1")


def _linha_do_tempo(t):
    """jogador -> lista de (tipo, pontos, adversário, cor)."""
    h = {i: [] for i in t.jogadores}
    for r in t.rodadas:
        feito, presentes = set(), set()
        for p in r.partidas:
            presentes |= {p.brancas, p.pretas}
            if p.resultado is None:
                feito |= {p.brancas, p.pretas}
                continue
            b, n = _PTS[p.resultado]
            jog = p.resultado in _JOGADAS
            for eu, ele, cor, pt in ((p.brancas, p.pretas, "B", b), (p.pretas, p.brancas, "P", n)):
                tipo = "jogo" if jog else ("wo+" if pt else "wo-")
                h[eu].append((tipo, pt, ele, cor))
                feito.add(eu)
        if r.folga is not None:
            h[r.folga].append(("folga", 2, None, None))
            feito.add(r.folga)
        for i in t.jogadores:
            if i not in feito:
                h[i].append(("falta", 0, None, None))
    return h


def tabela(t) -> dict[int, dict]:
    h = _linha_do_tempo(t)
    pts = {i: sum(x[1] for x in l) for i, l in h.items()}

    def ajustada(i):
        l = h[i]
        total = 0
        for k, x in enumerate(l):
            so_faltas_depois = all(y[0] in ("falta", "wo-") for y in l[k + 1:])
            total += 1 if x[0] == "falta" and so_faltas_depois else x[1]
        return total

    saida = {}
    for i, l in h.items():
        vals = []
        for tipo, _, ele, _ in l:
            if tipo == "jogo":
                vals.append((ajustada(ele), False))
            elif tipo in ("wo+", "wo-"):
                vals.append((min(pts[i], ajustada(ele)), tipo == "wo-"))
            else:
                vals.append((min(pts[i], t.total_rodadas), tipo == "falta"))
        bh = sum(v for v, _ in vals)
        voluntarias = sorted(v for v, vol in vals if vol)
        corte = voluntarias[0] if voluntarias else min((v for v, _ in vals), default=0)
        saida[i] = {
            "pontos": pts[i], "buchholz": bh, "buchholz_corte": bh - corte,
            "vitorias": sum(x[0] == "jogo" and x[1] == 2 for x in l),
            "vitorias_pretas": sum(x[0] == "jogo" and x[1] == 2 and x[3] == "P" for x in l),
        }
    return saida


def direto(t, grupo, max_faltas=7):
    """Partição do grupo por confronto direto; None se caro demais para conferir."""
    grupo = sorted(grupo)
    if len(grupo) == 1:
        return [grupo]
    jogos = {}
    for r in t.rodadas:
        for p in r.partidas:
            if p.resultado in _JOGADAS and p.brancas in grupo and p.pretas in grupo:
                chave = (min(p.brancas, p.pretas), max(p.brancas, p.pretas))
                b, n = _PTS[p.resultado]
                jogos.setdefault(chave, []).append((b, n) if p.brancas < p.pretas else (n, b))
    pares = [(a, b) for k, a in enumerate(grupo) for b in grupo[k + 1:]]
    faltas = [x for x in pares if x not in jogos]
    if len(faltas) > max_faltas:
        return None
    base = {i: 0.0 for i in grupo}
    for (a, b), rs in jogos.items():
        base[a] += sum(x for x, _ in rs) / len(rs)
        base[b] += sum(y for _, y in rs) / len(rs)
    if not faltas:
        valores = sorted(set(base.values()), reverse=True)
        if len(valores) == 1:
            return [grupo]
        saida = []
        for v in valores:
            sub = direto(t, [i for i in grupo if base[i] == v], max_faltas)
            if sub is None:
                return None
            saida += sub
        return saida
    cenarios = []
    for comb in product(((2, 0), (1, 1), (0, 2)), repeat=len(faltas)):
        c = dict(base)
        for (a, b), (x, y) in zip(faltas, comb):
            c[a] += x
            c[b] += y
        cenarios.append(c)
    resto, ordem = list(grupo), []
    while len(resto) > 1:
        certo = [i for i in resto
                 if all(c[i] > c[o] for c in cenarios for o in resto if o != i)]
        if not certo:
            break
        ordem.append([certo[0]])
        resto.remove(certo[0])
    if not ordem:
        return [grupo]
    sub = direto(t, resto, max_faltas)
    return None if sub is None else ordem + sub


def conferir(t, linhas) -> list[str]:
    """Compara a classificação oficial com a recalculada aqui."""
    erros = []
    tab = tabela(t)
    if sorted(x.id for x in linhas) != sorted(t.jogadores):
        return ["Classificação não contém exatamente os jogadores do torneio"]
    for x in linhas:
        for campo, valor in tab[x.id].items():
            if getattr(x, campo) != valor:
                erros.append(f"{campo} do jogador {x.id}: {getattr(x, campo)} != {valor}")
    grupos = {}
    for x in linhas:
        grupos.setdefault(x.pontos, []).append(x)
    if [x.pontos for x in linhas] != sorted((x.pontos for x in linhas), reverse=True):
        erros.append("Classificação fora de ordem de pontos")
    if t.criterios[:1] != ["confronto_direto"]:
        return erros
    for g in grupos.values():
        partes = direto(t, [x.id for x in g])
        if partes is None:
            continue
        nivel = {i: k for k, sub in enumerate(partes) for i in sub}
        chaves = [(nivel[x.id],) + tuple(-tab[x.id][c] for c in t.criterios[1:])
                  + (x.sorteio,) for x in g]
        if chaves != sorted(chaves):
            erros.append(f"Desempate incorreto no grupo {[x.id for x in g]}")
    return erros
