"""Ponte entre o torneio (domínio) e a entrada do motor de emparceiramento."""
from __future__ import annotations

from .dominio import Torneio
from .motor.modelos import Estado, JogadorEstado


def montar_estado(t: Torneio, total_rodadas: int | None = None) -> Estado:
    """Estado para emparceirar a próxima rodada ainda não publicada."""
    pontos, cores, folgas = t.pontos(), t.cores(), t.folgas()
    ultima = t.rodada_atual.folga if t.rodada_atual else None
    numero = t.numero_proxima
    return Estado(
        rodada=numero,
        total_rodadas=total_rodadas or t.total_rodadas,
        jogadores=[JogadorEstado(j.id, j.rating, pontos[j.id], cores[j.id],
                                 folgas[j.id], j.id == ultima)
                   for j in sorted(t.ativos, key=lambda j: j.id)],
        proibidos=sorted(t.pares_proibidos()),
        politica_folga=t.politica_folga,
        semente=t.semente,
        plano=[r for r in t.plano if r["numero"] >= numero],
    )
