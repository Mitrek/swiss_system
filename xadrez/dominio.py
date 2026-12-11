"""Modelo de domínio do torneio (em memória, sem banco de dados nem web).

Pontuação interna em MEIOS-PONTOS inteiros: vitória=2, empate=1, derrota=0.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field

# --- Resultados -------------------------------------------------------------
BRANCAS = "1-0"
EMPATE = "1/2"
PRETAS = "0-1"
WO_BRANCAS = "WO-B"   # brancas vencem por ausência das pretas
WO_PRETAS = "WO-P"    # pretas vencem por ausência das brancas
WO_DUPLO = "WO-D"     # ninguém compareceu: 0-0

PONTOS = {
    BRANCAS: (2, 0),
    EMPATE: (1, 1),
    PRETAS: (0, 2),
    WO_BRANCAS: (2, 0),
    WO_PRETAS: (0, 2),
    WO_DUPLO: (0, 0),
}
RESULTADOS_JOGADOS = {BRANCAS, EMPATE, PRETAS}
PONTOS_FOLGA = 2

# --- Situação do jogador ----------------------------------------------------
ATIVO = "ativo"
INATIVO = "inativo"          # ausente temporário; pode voltar
DESISTENTE = "desistente"

# --- Políticas do W.O. administrativo ----------------------------------------
FOLGA_LITERAL = "literal"
FOLGA_NAO_CONSECUTIVA = "nao_consecutivo"
FOLGA_MAX_UMA = "max_um"
POLITICAS_FOLGA = {
    FOLGA_MAX_UMA: "Máximo de um W.O. administrativo por jogador",
    FOLGA_NAO_CONSECUTIVA: "Proibir W.O. administrativo em rodadas consecutivas",
    FOLGA_LITERAL: "Regra literal (pode repetir o mesmo jogador)",
}

CRITERIOS_PADRAO = [
    "confronto_direto", "buchholz_corte", "buchholz",
    "vitorias", "vitorias_pretas",
]


def par(a: int, b: int) -> tuple[int, int]:
    """Identidade de um confronto, independente das cores."""
    return (a, b) if a < b else (b, a)


def sorteio(semente: int, finalidade: str, jogador_id: int) -> int:
    """Número de sorteio reproduzível: mesma semente e finalidade, mesmo valor."""
    texto = f"{semente}|{finalidade}|{jogador_id}".encode()
    return int.from_bytes(hashlib.sha256(texto).digest()[:6], "big")


@dataclass
class Jogador:
    id: int
    nome: str
    rating: int = 0
    situacao: str = ATIVO


@dataclass
class Partida:
    brancas: int
    pretas: int
    resultado: str | None = None
    mesa: int = 0
    id: int | None = None
    revisao: int = 0


@dataclass
class Rodada:
    numero: int
    partidas: list[Partida] = field(default_factory=list)
    folga: int | None = None
    arbitro: int | None = None
    substituto: int | None = None
    origem: str = ""
    situacao_solver: str = ""

    @property
    def concluida(self) -> bool:
        return all(p.resultado for p in self.partidas)

    @property
    def pendentes(self) -> int:
        return sum(1 for p in self.partidas if not p.resultado)

    def participantes(self) -> set[int]:
        ids = {x for p in self.partidas for x in (p.brancas, p.pretas)}
        if self.folga is not None:
            ids.add(self.folga)
        return ids


@dataclass
class Torneio:
    total_rodadas: int = 7
    semente: int = 1
    politica_folga: str = FOLGA_MAX_UMA
    criterios: list[str] = field(default_factory=lambda: list(CRITERIOS_PADRAO))
    jogadores: dict[int, Jogador] = field(default_factory=dict)
    rodadas: list[Rodada] = field(default_factory=list)
    # pares cuja repetição foi expressamente autorizada pelo organizador
    # (um elemento por repetição autorizada)
    repeticoes_autorizadas: list[tuple[int, int]] = field(default_factory=list)
    # plano de contingência: [{"numero", "mesas": [(a, b)], "folga"}]
    plano: list[dict] = field(default_factory=list)

    # -- consultas simples ----------------------------------------------------
    @property
    def ativos(self) -> list[Jogador]:
        return [j for j in self.jogadores.values() if j.situacao == ATIVO]

    @property
    def rodada_atual(self) -> Rodada | None:
        return self.rodadas[-1] if self.rodadas else None

    @property
    def numero_proxima(self) -> int:
        return len(self.rodadas) + 1

    @property
    def encerrado(self) -> bool:
        return (len(self.rodadas) >= self.total_rodadas and bool(self.rodadas)
                and self.rodadas[-1].concluida)

    def pontos(self) -> dict[int, int]:
        total = {i: 0 for i in self.jogadores}
        for r in self.rodadas:
            for p in r.partidas:
                if p.resultado:
                    b, n = PONTOS[p.resultado]
                    total[p.brancas] += b
                    total[p.pretas] += n
            if r.folga is not None:
                total[r.folga] += PONTOS_FOLGA
        return total

    def confrontos(self) -> Counter:
        """Quantas vezes cada par já foi emparceirado (inclusive por W.O.)."""
        return Counter(par(p.brancas, p.pretas)
                       for r in self.rodadas for p in r.partidas)

    def pares_proibidos(self) -> set[tuple[int, int]]:
        autorizados = Counter(par(*x) for x in self.repeticoes_autorizadas)
        return {k for k, n in self.confrontos().items() if n > autorizados[k]}

    def cores(self) -> dict[int, str]:
        """Sequência de cores ('B'/'P') das partidas efetivamente disputadas."""
        seq = {i: "" for i in self.jogadores}
        for r in self.rodadas:
            for p in r.partidas:
                if p.resultado in RESULTADOS_JOGADOS:
                    seq[p.brancas] += "B"
                    seq[p.pretas] += "P"
        return seq

    def folgas(self) -> Counter:
        return Counter(r.folga for r in self.rodadas if r.folga is not None)


def formatar_pontos(meios: int) -> str:
    """5 -> '2½' (pontuação convencional do xadrez)."""
    inteiro, meio = divmod(meios, 2)
    if not meio:
        return str(inteiro)
    return f"{inteiro}½" if inteiro else "½"


def formatar_decimal(meios: int) -> str:
    """5 -> '2,5' (telão)."""
    return f"{meios // 2},5" if meios % 2 else str(meios // 2)


def max_rodadas(n: int) -> int:
    """Máximo de rodadas sem repetir adversários com n jogadores."""
    if n < 2:
        return 0
    return n - 1 if n % 2 == 0 else n
