"""Entrada e saída do motor de emparceiramento (estruturas serializáveis em JSON)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

# --- Situações distintas exigidas pelo regulamento do projeto ------------------
OTIMA = "OTIMA"
VALIDA = "VALIDA_SEM_GARANTIA"
TEMPO_ESGOTADO = "TEMPO_ESGOTADO"
INVIAVEL = "INVIAVEL_COMPROVADA"
ERRO = "ERRO_INTERNO"

DESCRICAO_SITUACAO = {
    OTIMA: "Solução ótima encontrada",
    VALIDA: "Solução válida, sem garantia de otimalidade",
    TEMPO_ESGOTADO: "Tempo limite atingido sem nova solução (não é prova de impossibilidade)",
    INVIAVEL: "Inviabilidade matematicamente comprovada",
    ERRO: "Erro interno de processamento",
}

# --- Origem do emparceiramento --------------------------------------------------
ORIGEM_SOLVER = "SOLVER"
ORIGEM_PLANO = "PLANO_CONTINGENCIA"
ORIGEM_RESERVA = "SOLVER_RESERVA"
ORIGEM_MANUAL = "MANUAL"

DESCRICAO_ORIGEM = {
    ORIGEM_SOLVER: "Otimizador (CP-SAT)",
    ORIGEM_PLANO: "Plano de contingência armazenado",
    ORIGEM_RESERVA: "Solucionador reserva",
    ORIGEM_MANUAL: "Ajuste manual do organizador",
}


@dataclass
class JogadorEstado:
    id: int
    rating: int = 0
    pontos: int = 0            # meios-pontos
    cores: str = ""            # somente partidas efetivamente disputadas
    folgas: int = 0            # W.O. administrativos já recebidos
    folga_anterior: bool = False

    @property
    def saldo_cor(self) -> int:
        return self.cores.count("B") - self.cores.count("P")


@dataclass
class Estado:
    """Tudo o que o motor precisa saber para emparceirar a rodada `rodada`."""
    rodada: int
    total_rodadas: int
    jogadores: list[JogadorEstado]
    proibidos: list[tuple[int, int]] = field(default_factory=list)
    politica_folga: str = "max_um"
    semente: int = 1
    plano: list[dict] = field(default_factory=list)  # rodadas `rodada`..total

    @property
    def restantes(self) -> int:
        return self.total_rodadas - self.rodada + 1

    @property
    def impar(self) -> bool:
        return len(self.jogadores) % 2 == 1

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Estado":
        d = dict(d)
        d["jogadores"] = [JogadorEstado(**j) for j in d["jogadores"]]
        d["proibidos"] = [tuple(p) for p in d["proibidos"]]
        return cls(**d)


@dataclass
class Resultado:
    situacao: str
    origem: str | None = None
    rodada: dict | None = None          # {"numero", "mesas": [[b, p]], "folga"}
    plano: list[dict] = field(default_factory=list)   # rodadas seguintes
    etapas: list[dict] = field(default_factory=list)  # objetivos e valores
    mensagens: list[str] = field(default_factory=list)
    tempo: float = 0.0
    causa: str | None = None           # por que se recorreu à contingência
    conjunto: bool = False              # precisou do modelo com todas as rodadas

    @property
    def ok(self) -> bool:
        return self.rodada is not None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Resultado":
        return cls(**d)


def ordem_folga(estado: Estado) -> list[int]:
    """Candidatos ao W.O. administrativo, na ordem regulamentar.

    Menos partidas disputadas > maior pontuação > maior rating > sorteio.
    A política (máx. um / não consecutivo) é aplicada como restrição, não aqui.
    """
    from ..dominio import sorteio
    return [j.id for j in sorted(
        estado.jogadores,
        key=lambda j: (len(j.cores), -j.pontos, -j.rating,
                       sorteio(estado.semente, f"folga{estado.rodada}", j.id)))]


def folga_permitida(j: JogadorEstado, politica: str) -> bool:
    if politica == "max_um":
        return j.folgas == 0
    if politica == "nao_consecutivo":
        return not j.folga_anterior
    return True
