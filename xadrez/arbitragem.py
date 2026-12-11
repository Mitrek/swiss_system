"""Designação do árbitro de cada rodada."""
from __future__ import annotations

from .dominio import Jogador, Partida, sorteio


def ordem_arbitros(jogadores: list[Jogador], pontos: dict[int, int], semente: int,
                   numero_rodada: int) -> list[int]:
    """Maior rating > maior pontuação > sorteio."""
    return [j.id for j in sorted(
        jogadores, key=lambda j: (-j.rating, -pontos.get(j.id, 0),
                                  sorteio(semente, f"arbitro{numero_rodada}", j.id)))]


def designar(jogadores: list[Jogador], mesas, folga: int | None, pontos: dict[int, int],
             semente: int, numero_rodada: int) -> tuple[int | None, int | None]:
    """(árbitro, substituto) da rodada.

    O substituto atua quando a divergência envolve a partida do árbitro; por isso
    nunca é o adversário do árbitro, salvo se não houver mais ninguém.
    """
    ordem = ordem_arbitros(jogadores, pontos, semente, numero_rodada)
    if not ordem:
        return None, None
    arbitro = folga if folga is not None else ordem[0]
    envolvidos = {arbitro}
    for m in mesas:
        if arbitro in m:
            envolvidos |= set(m)
    substituto = next((i for i in ordem if i not in envolvidos), None)
    if substituto is None:
        substituto = next((i for i in ordem if i != arbitro), None)
    return arbitro, substituto


def arbitro_da_mesa(partida: Partida, arbitro: int | None, ordem: list[int]) -> int | None:
    """Quem decide uma divergência nesta mesa específica."""
    envolvidos = (partida.brancas, partida.pretas)
    if arbitro is not None and arbitro not in envolvidos:
        return arbitro
    return next((i for i in ordem if i not in envolvidos), None)
