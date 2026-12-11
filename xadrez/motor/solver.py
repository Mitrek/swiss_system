"""Modelo matemático do emparceiramento em OR-Tools CP-SAT.

Jogadores são vértices; confrontos ainda não realizados são arestas. Cada rodada
é um emparelhamento perfeito (mais uma folga, se o número for ímpar), e os
emparelhamentos de todas as rodadas restantes devem ser disjuntos entre si.
Ver docs/ALGORITMO.md.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from ..dominio import par, sorteio
from .modelos import Estado, folga_permitida, ordem_folga

# Violações graves de cor vêm antes da proximidade de pontos (como na FIDE, onde são
# absolutas). Medição que embasou a escolha: docs/ALGORITMO.md.
CORES_GRAVES_PRIMEIRO = True

ENCONTRADA = "ENCONTRADA"          # com todas as etapas ótimas
ENCONTRADA_PARCIAL = "PARCIAL"     # válida; alguma etapa sem prova de otimalidade
IMPOSSIVEL = "IMPOSSIVEL"          # prova de inviabilidade do CP-SAT
DESCONHECIDO = "DESCONHECIDO"      # tempo esgotado sem solução: NÃO é prova


@dataclass
class Saida:
    status: str
    rodadas: list[dict] = field(default_factory=list)
    etapas: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in (ENCONTRADA, ENCONTRADA_PARCIAL)


class _Modelo:
    """CP-SAT sobre `n_rodadas` rodadas a partir de `estado.rodada`."""

    def __init__(self, estado: Estado, n_rodadas: int, fixa: dict | None = None,
                 max_repeticoes: bool = False, politica: str | None = None):
        self.e = estado
        self.n = n_rodadas
        self.politica = politica or estado.politica_folga
        self.m = cp_model.CpModel()
        self.ids = [j.id for j in estado.jogadores]
        proibidos = {par(*p) for p in estado.proibidos}
        todos = [par(a, b) for a, b in itertools.combinations(self.ids, 2)]
        self.pares = todos if max_repeticoes else [p for p in todos if p not in proibidos]

        # Rodada atual: variável orientada (brancas, pretas). Futuras: só o par.
        self.w = {}
        for a, b in self.pares:
            self.w[a, b] = self.m.new_bool_var("")
            self.w[b, a] = self.m.new_bool_var("")
        self.x = {(r, p): self.m.new_bool_var("")
                  for r in range(1, n_rodadas) for p in self.pares}
        self.f = ({(r, i): self.m.new_bool_var("")
                   for r in range(n_rodadas) for i in self.ids}
                  if estado.impar else {})

        self._uma_vez_por_rodada()
        if max_repeticoes:
            self._penalizar_repeticoes(proibidos)
        elif n_rodadas > 1:
            for p in self.pares:
                self.m.add_at_most_one(self._ocorrencias(p))
        if estado.impar:
            self._restringir_folgas()
        if fixa:
            for b, p in fixa["mesas"]:
                self.m.add(self.w[b, p] == 1)
        elif not max_repeticoes:
            self._quebrar_simetria()

    # -- restrições obrigatórias -------------------------------------------------
    def _ocorrencias(self, p):
        a, b = p
        return [self.w[a, b], self.w[b, a]] + [self.x[r, p] for r in range(1, self.n)]

    def _uma_vez_por_rodada(self):
        for r in range(self.n):
            inc = {i: [] for i in self.ids}
            for a, b in self.pares:
                vs = [self.w[a, b], self.w[b, a]] if r == 0 else [self.x[r, (a, b)]]
                inc[a] += vs
                inc[b] += vs
            for i in self.ids:
                if self.f:
                    inc[i].append(self.f[r, i])
                self.m.add_exactly_one(inc[i])
            if self.f:
                self.m.add_exactly_one(self.f[r, i] for i in self.ids)

    def _restringir_folgas(self):
        for j in self.e.jogadores:
            if not folga_permitida(j, self.politica):
                self.m.add(self.f[0, j.id] == 0)
            if self.politica == "max_um":
                if j.folgas:
                    for r in range(1, self.n):
                        self.m.add(self.f[r, j.id] == 0)
                else:
                    self.m.add_at_most_one(self.f[r, j.id] for r in range(self.n))
            elif self.politica == "nao_consecutivo":
                for r in range(self.n - 1):
                    self.m.add_at_most_one([self.f[r, j.id], self.f[r + 1, j.id]])

    def _quebrar_simetria(self):
        """As rodadas futuras são intercambiáveis: ordena pelo adversário do 1º
        jogador. Não vale com a política 'não consecutivo', em que a ordem importa."""
        if self.n < 3 or not self.ids:
            return
        if self.f and self.politica == "nao_consecutivo":
            return
        p0 = self.ids[0]
        def indice(r):
            return sum(k * self.x[r, par(p0, o)] for k, o in enumerate(self.ids)
                       if o != p0 and (r, par(p0, o)) in self.x)
        for r in range(1, self.n - 1):
            self.m.add(indice(r) <= indice(r + 1))

    def _penalizar_repeticoes(self, proibidos):
        self.excessos = []
        for p in self.pares:
            base = 1 if p in proibidos else 0
            exc = self.m.new_int_var(0, self.n, "")
            self.m.add(exc >= sum(self._ocorrencias(p)) + base - 1)
            self.excessos.append(exc)
        self.m.minimize(sum(self.excessos))

    # -- resolução ----------------------------------------------------------------
    def sugerir(self, rodadas: list[dict]):
        """Warm start a partir de um plano conhecido."""
        self.m.clear_hints()
        for r, rod in enumerate(rodadas[:self.n]):
            mesas = [tuple(m) for m in rod["mesas"]]
            if r == 0:
                escolhidas = set(mesas)
                for k, v in self.w.items():
                    self.m.add_hint(v, int(k in escolhidas))
            else:
                escolhidas = {par(*m) for m in mesas}
                for p in self.pares:
                    self.m.add_hint(self.x[r, p], int(p in escolhidas))
            for i in self.ids if self.f else ():
                self.m.add_hint(self.f[r, i], int(rod["folga"] == i))

    def resolver(self, limite: float, trabalhadores: int):
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = max(limite, 0.001)
        s.parameters.num_workers = trabalhadores
        s.parameters.random_seed = self.e.semente % (2**31 - 1)
        st = s.solve(self.m)
        return s, st

    def extrair(self, s) -> list[dict]:
        saida = []
        for r in range(self.n):
            if r == 0:
                mesas = [list(k) for k, v in self.w.items() if s.boolean_value(v)]
            else:
                mesas = [list(p) for p in self.pares if s.boolean_value(self.x[r, p])]
            folga = next((i for i in self.ids
                          if self.f and s.boolean_value(self.f[r, i])), None)
            saida.append({"numero": self.e.rodada + r, "mesas": mesas, "folga": folga})
        return saida

    # -- objetivos hierárquicos da rodada atual --------------------------------------
    def soma_pares(self, custo):
        return [(c, v) for (a, b), v in self.w.items() if (c := custo(a, b))]

    def soma_cores(self, custo):
        """custo(jogador, sinal), sinal +1 = brancas, -1 = pretas."""
        jog = {j.id: j for j in self.e.jogadores}
        return self.soma_pares(lambda a, b: custo(jog[a], +1) + custo(jog[b], -1))


def _viola_grave(j, sinal) -> int:
    cor = "B" if sinal > 0 else "P"
    tres_seguidas = j.cores[-2:] == cor * 2
    desequilibrio = abs(j.saldo_cor + sinal) >= 3
    return int(tres_seguidas or desequilibrio)


def _custo_metades(estado: Estado, folga: int | None):
    """Afastamento do ideal suíço: metade superior x inferior de cada grupo.

    Dentro do grupo de pontuação (ordenado por rating), o ideal é enfrentar quem
    está meia tabela abaixo. Entre grupos, o ideal é o último de cima contra o
    primeiro de baixo.
    """
    grupos: dict[int, list] = {}
    for j in estado.jogadores:
        if j.id != folga:
            grupos.setdefault(j.pontos, []).append(j)
    pos, tam, pts = {}, {}, {}
    for pontos, g in grupos.items():
        g.sort(key=lambda j: (-j.rating, sorteio(estado.semente, "ordem_inicial", j.id)))
        for k, j in enumerate(g):
            pos[j.id], tam[j.id], pts[j.id] = k, len(g), pontos

    def custo(a, b):
        if a not in pos or b not in pos:
            return 0
        if pts[a] == pts[b]:
            return (abs(pos[a] - pos[b]) - tam[a] // 2) ** 2
        if pts[a] < pts[b]:
            a, b = b, a
        return (tam[a] - 1 - pos[a] + pos[b]) ** 2
    return custo


def otimizar(estado: Estado, n_rodadas: int, limite: float,
             trabalhadores: int = 1, dica: list[dict] | None = None) -> Saida:
    """Otimização lexicográfica: o ótimo de cada etapa vira restrição da seguinte."""
    prazo = time.monotonic() + limite
    mod = _Modelo(estado, n_rodadas)
    if dica:
        mod.sugerir(dica)

    s, st = mod.resolver(limite, trabalhadores)
    if st == cp_model.INFEASIBLE:
        return Saida(IMPOSSIVEL)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Saida(DESCONHECIDO)
    melhor = mod.extrair(s)
    etapas, provado = [], True
    jog = {j.id: j for j in estado.jogadores}

    def maior_desequilibrio():
        pior = mod.m.new_int_var(0, estado.total_rodadas + 1, "")
        for i in mod.ids:
            delta = (sum(v for (a, _), v in mod.w.items() if a == i)
                     - sum(v for (_, b), v in mod.w.items() if b == i))
            mod.m.add(pior >= jog[i].saldo_cor + delta)
            mod.m.add(pior >= -(jog[i].saldo_cor + delta))
        return [(1, pior)]

    def etapa_folga():
        ordem = {i: k for k, i in enumerate(ordem_folga(estado))}
        return [(ordem[i], mod.f[0, i]) for i in mod.ids if ordem[i]]

    objetivos = [
        ("Ordem regulamentar do W.O. administrativo", etapa_folga if mod.f else list),
        ("Violações graves de cor", lambda: mod.soma_cores(_viola_grave)),
        ("Diferenças de pontuação (soma dos quadrados)", lambda: mod.soma_pares(
            lambda a, b: (jog[a].pontos - jog[b].pontos) ** 2)),
        ("Maior desequilíbrio individual de cores", maior_desequilibrio
            if estado.rodada > 1 else list),
        ("Soma dos desequilíbrios de cores", lambda: mod.soma_cores(
            lambda j, sg: (j.saldo_cor + sg) ** 2 if j.saldo_cor else 0)),
        ("Cor repetida em relação à partida anterior", lambda: mod.soma_cores(
            lambda j, sg: int(j.cores[-1:] == ("B" if sg > 0 else "P")))),
        ("Metade superior x metade inferior", lambda: mod.soma_pares(
            _custo_metades(estado, melhor[0]["folga"]))),
        ("Sorteio de cores e desempates", lambda: mod.soma_pares(
            lambda a, b: sorteio(estado.semente, f"mesa{estado.rodada}-{a}", b) % 100)),
    ]

    if not CORES_GRAVES_PRIMEIRO:
        objetivos[1], objetivos[2] = objetivos[2], objetivos[1]

    for nome, monta in objetivos:
        termos = monta()
        if not termos:
            continue
        resto = prazo - time.monotonic()
        if resto <= 0.005:
            provado = False
            break
        expr = sum(c * v for c, v in termos)
        mod.m.minimize(expr)
        mod.sugerir(melhor)
        s, st = mod.resolver(resto, trabalhadores)
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            provado = False     # mantém a melhor solução já conhecida
            break
        melhor = mod.extrair(s)
        valor = round(s.objective_value)
        otimo = st == cp_model.OPTIMAL
        provado &= otimo
        etapas.append({"nome": nome, "valor": valor, "otimo": otimo})
        mod.m.add(expr <= valor)
    return Saida(ENCONTRADA if provado else ENCONTRADA_PARCIAL, melhor, etapas)


def estender(estado: Estado, primeira: dict, limite: float,
             trabalhadores: int = 1, dica: list[dict] | None = None) -> Saida:
    """Fixa a rodada atual e procura uma sequência válida para todas as seguintes."""
    if estado.restantes <= 1:
        return Saida(ENCONTRADA, [primeira])
    mod = _Modelo(estado, estado.restantes, fixa=primeira)
    if dica:
        mod.sugerir([primeira] + dica)
    return _viabilidade(mod, limite, trabalhadores)


def viavel(estado: Estado, n_rodadas: int, limite: float, trabalhadores: int = 1,
           politica: str | None = None, dica: list[dict] | None = None) -> Saida:
    """Somente viabilidade, sem otimização."""
    if n_rodadas <= 0:
        return Saida(ENCONTRADA, [])
    mod = _Modelo(estado, n_rodadas, politica=politica)
    if dica:
        mod.sugerir(dica)
    return _viabilidade(mod, limite, trabalhadores)


def minimizar_repeticoes(estado: Estado, limite: float, trabalhadores: int = 1) -> Saida:
    """Diagnóstico: conclui o torneio com o mínimo de confrontos repetidos.

    Nunca é usado automaticamente; só alimenta as alternativas ao organizador.
    """
    mod = _Modelo(estado, estado.restantes, max_repeticoes=True)
    return _viabilidade(mod, limite, trabalhadores)


def _viabilidade(mod: _Modelo, limite: float, trabalhadores: int) -> Saida:
    s, st = mod.resolver(limite, trabalhadores)
    if st == cp_model.INFEASIBLE:
        return Saida(IMPOSSIVEL)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Saida(DESCONHECIDO)
    status = ENCONTRADA if st == cp_model.OPTIMAL else ENCONTRADA_PARCIAL
    return Saida(status, mod.extrair(s))
