"""Contingência: plano armazenado e solucionador reserva.

Não importa o OR-Tools, para que o processo do site possa usar este módulo mesmo
que a biblioteca esteja quebrada.
"""
from __future__ import annotations

from .. import validador
from ..dominio import par, sorteio
from . import modelos as M
from . import reserva
from .modelos import Estado, Resultado


def validar(estado: Estado, rodadas: list[dict]) -> list[str]:
    anterior = next((j.id for j in estado.jogadores if j.folga_anterior), None)
    erros = validador.validar_sequencia(
        [j.id for j in estado.jogadores], rodadas, estado.proibidos,
        {j.id: j.folgas for j in estado.jogadores}, anterior, estado.politica_folga)
    if len(rodadas) != estado.restantes:
        erros.append(f"Sequência com {len(rodadas)} rodadas; esperadas {estado.restantes}")
    return erros


def plano_valido(estado: Estado) -> bool:
    return bool(estado.plano) and not validar(estado, estado.plano)


def definir_cores(estado: Estado, mesas) -> list[list[int]]:
    """Cores para confrontos que vieram sem otimização (plano ou reserva)."""
    jog = {j.id: j for j in estado.jogadores}

    def custo(j, sinal):
        cor = "B" if sinal > 0 else "P"
        return (100 * (j.cores[-2:] == cor * 2 or abs(j.saldo_cor + sinal) >= 3)
                + 10 * ((j.saldo_cor + sinal) ** 2 - j.saldo_cor ** 2)
                + 5 * (j.cores[-1:] == cor))
    saida = []
    for a, b in mesas:
        x, y = jog[a], jog[b]
        ab = custo(x, 1) + custo(y, -1)
        ba = custo(y, 1) + custo(x, -1)
        desempate = sorteio(estado.semente, f"cor{estado.rodada}-{par(a, b)}", 0) % 2
        trocar = ba < ab or (ba == ab and desempate)
        saida.append([b, a] if trocar else [a, b])
    return saida


def ordenar_mesas(estado: Estado, mesas) -> list[list[int]]:
    """Mesa 1 = confronto com os jogadores de maior pontuação."""
    jog = {j.id: j for j in estado.jogadores}

    def chave(m):
        a, b = jog[m[0]], jog[m[1]]
        return (-max(a.pontos, b.pontos), -(a.pontos + b.pontos),
                -max(a.rating, b.rating), min(m))
    return sorted((list(m) for m in mesas), key=chave)


def avisos_folga(estado: Estado, folga: int | None) -> list[str]:
    if folga is None:
        return []
    avisos = []
    ordem = M.ordem_folga(estado)
    j = next(j for j in estado.jogadores if j.id == folga)
    if j.folga_anterior:
        avisos.append("ALERTA: o mesmo jogador recebe W.O. administrativo em rodadas consecutivas.")
    elif j.folgas:
        avisos.append(f"ALERTA: este jogador já recebeu {j.folgas} W.O. administrativo(s).")
    pulados = ordem[:ordem.index(folga)]
    if pulados:
        mapa = {x.id: x for x in estado.jogadores}
        barrados = [i for i in pulados if not M.folga_permitida(mapa[i], estado.politica_folga)]
        if len(barrados) < len(pulados):
            avisos.append("O primeiro candidato ao W.O. administrativo não foi escolhido "
                          "porque inviabilizaria os confrontos desta ou das próximas rodadas.")
        else:
            avisos.append("A regra literal indicaria outro jogador para o W.O. administrativo; "
                          "a configuração que limita repetições foi aplicada.")
    return avisos


def recorrer(estado: Estado, situacao: str, mensagens: list[str],
                  limite: float) -> Resultado:
    """Plano armazenado e, na falta dele, o solucionador reserva."""
    rodadas, origem = None, None
    if plano_valido(estado):
        rodadas, origem = estado.plano, M.ORIGEM_PLANO
        mensagens = mensagens + ["Usado o plano de contingência previamente validado."]
    else:
        try:
            st, achadas = reserva.resolver(estado, min(max(limite, 0.5), 5.0), estado.semente)
        except Exception:
            st, achadas = reserva.LIMITE, []
        if st == reserva.ENCONTRADA and not validar(estado, achadas):
            rodadas, origem = achadas, M.ORIGEM_RESERVA
            mensagens = mensagens + ["Usado o solucionador reserva."]
        elif st == reserva.IMPOSSIVEL:
            return Resultado(M.INVIAVEL, mensagens=mensagens + [
                "A busca exaustiva comprovou que não há sequência válida."])
    if rodadas is None:
        return Resultado(situacao, mensagens=mensagens, causa=situacao)
    mesas = ordenar_mesas(estado, definir_cores(estado, rodadas[0]["mesas"]))
    atual = {"numero": estado.rodada, "mesas": mesas, "folga": rodadas[0]["folga"]}
    return Resultado(M.VALIDA, origem, atual, list(rodadas[1:]), [],
                     mensagens + avisos_folga(estado, atual["folga"]),
                     causa=situacao)
