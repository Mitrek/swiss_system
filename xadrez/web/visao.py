"""Transforma o estado do torneio no que as páginas mostram."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

from .. import dominio as D
from ..arbitragem import arbitro_da_mesa
from ..classificacao import FOLGA, NOMES_CRITERIOS, WO_GANHO, WO_PERDIDO, calcular
from ..dominio import formatar_decimal, formatar_pontos
from ..motor import modelos as M
from ..servicos import NOMES_RESULTADO, Foto, Gerenciador, ordem_de_arbitragem

PLACAR = {D.BRANCAS: ("1", "0"), D.EMPATE: ("½", "½"), D.PRETAS: ("0", "1"),
          D.WO_BRANCAS: ("1", "0"), D.WO_PRETAS: ("0", "1"), D.WO_DUPLO: ("0", "0")}


def nome(t: D.Torneio, i: int | None) -> str | None:
    return t.jogadores[i].nome if i in t.jogadores else None


def mesas(t: D.Torneio, rodada: D.Rodada, formatar=formatar_pontos) -> list[dict]:
    """Confrontos de uma rodada; pontuação = a que cada um tinha ao iniciá-la."""
    pts = D.Torneio(jogadores=t.jogadores,
                    rodadas=[r for r in t.rodadas if r.numero < rodada.numero]).pontos()
    ordem = ordem_de_arbitragem(t)

    def lado(i):
        j = t.jogadores[i]
        return {"id": i, "nome": j.nome, "rating": j.rating, "pontos": formatar(pts[i])}

    saida = []
    for p in rodada.partidas:
        arb = arbitro_da_mesa(p, rodada.arbitro, ordem)
        saida.append({
            "id": p.id, "mesa": p.mesa, "revisao": p.revisao, "resultado": p.resultado,
            "placar": PLACAR.get(p.resultado),
            "wo": bool(p.resultado) and p.resultado not in D.RESULTADOS_JOGADOS,
            "brancas": lado(p.brancas), "pretas": lado(p.pretas),
            # só informado quando difere do árbitro da rodada
            "arbitro": nome(t, arb) if arb != rodada.arbitro else None})
    return saida


def estado_geral(t: D.Torneio) -> str:
    if not t.rodadas:
        return "aguardando"
    if t.encerrado:
        return "encerrado"
    return "concluida" if t.rodada_atual.concluida else "andamento"


def ate_a_rodada(t: D.Torneio, numero: int) -> D.Torneio:
    """O torneio como estava ao fim de uma rodada, com quem já tinha participado.

    Usa os resultados vigentes: uma correção posterior aparece também aqui.
    """
    rodadas = t.rodadas[:numero]
    presentes = {i for r in rodadas for i in r.participantes()}
    return replace(t, rodadas=rodadas, jogadores={
        i: replace(j, situacao=D.ATIVO) for i, j in t.jogadores.items() if i in presentes})


def publico(f: Foto, numero: int | None = None) -> dict:
    """O que o telão mostra: a situação atual ou a do fim da rodada `numero`."""
    t = ate_a_rodada(f.torneio, numero) if numero else f.torneio
    r = t.rodada_atual
    return {
        "versao": f.versao, "nome": f.config["nome"], "ritmo": f.config["ritmo"],
        "estado": estado_geral(t), "rodada": len(t.rodadas), "total": t.total_rodadas,
        "mesas": mesas(t, r, formatar_decimal) if r else [],
        "arbitro": nome(t, r.arbitro) if r else None,
        "substituto": nome(t, r.substituto) if r else None,
        "folga": nome(t, r.folga) if r else None,
        "classificacao": [
            {"pos": x.posicao, "nome": t.jogadores[x.id].nome,
             "pontos": formatar_decimal(x.pontos), "corte": formatar_decimal(x.buchholz_corte),
             "total": formatar_decimal(x.buchholz), "v": x.vitorias, "e": x.empates,
             "d": x.derrotas, "fora": t.jogadores[x.id].situacao != D.ATIVO}
            for x in Gerenciador.classificacao(t)],
        "inscritos": len(t.ativos),
    }


def historico_jogador(t: D.Torneio, jid: int) -> tuple:
    linha = next(x for x in calcular(t) if x.id == jid)
    posicao = next((x.posicao for x in Gerenciador.classificacao(t) if x.id == jid), None)
    eventos = []
    for e in linha.eventos:
        if e.jogada:
            texto = {2: "Vitória", 1: "Empate", 0: "Derrota"}[e.pontos]
        else:
            texto = {FOLGA: "W.O. administrativo", WO_GANHO: "Vitória por W.O.",
                     WO_PERDIDO: "Derrota por W.O."}.get(e.categoria, "Não participou")
        eventos.append({"rodada": e.rodada, "adversario": nome(t, e.adversario),
                        "adversario_id": e.adversario,
                        "cor": {"B": "Brancas", "P": "Pretas"}[e.cor] if e.jogada else None,
                        "texto": texto, "pontos": e.pontos})
    return linha, posicao, eventos


ACOES = {
    "torneio_criado": "Torneio criado", "configuracao_alterada": "Configuração alterada",
    "jogador_adicionado": "Participante adicionado", "jogador_editado": "Participante editado",
    "jogador_removido": "Participante excluído", "situacao_jogador": "Situação alterada",
    "csv_importado": "Importação de CSV", "rodada_confirmada": "Rodada publicada",
    "rodada_cancelada": "Rodada cancelada", "resultado_lancado": "Resultado lançado",
    "resultado_corrigido": "Resultado corrigido",
    "emparceiramento_falhou": "Emparceiramento não encontrado",
    "flexibilizacao": "Regra flexibilizada", "backup_restaurado": "Backup restaurado",
    "backup_falhou": "Falha no backup",
}


def _texto(v) -> str:
    if isinstance(v, dict) and set(v) == {"de", "para"}:
        return f"{_texto(v['de'])} → {_texto(v['para'])}"
    if isinstance(v, list):
        return ", ".join(" x ".join(map(str, i)) if isinstance(i, list) else str(i) for i in v)
    return str(v)


def _detalhar(acao: str, d: dict) -> str:
    if acao in ("resultado_lancado", "resultado_corrigido"):
        de, para = (NOMES_RESULTADO.get(d.get(k), "pendente") for k in ("de", "para"))
        texto = f"Rodada {d['rodada']}, mesa {d['mesa']}: {de} → {para}"
        return texto + {"manter": " · confrontos mantidos",
                        "cancelar": " · rodada seguinte cancelada"}.get(d.get("decisao"), "")
    if acao == "rodada_confirmada":
        partes = [f"Rodada {d['numero']}",
                  M.DESCRICAO_ORIGEM.get(d.get("origem"), str(d.get("origem")))]
        if d.get("sem_garantia"):
            partes.append("SEM garantia de continuidade")
        if d.get("repeticoes_autorizadas"):
            partes.append("com repetição autorizada")
        if d.get("justificativa"):
            partes.append(f"justificativa: {d['justificativa']}")
        return " · ".join(partes)
    return " · ".join(f"{k.replace('_', ' ')}: {_texto(v)}" for k, v in d.items()
                      if k not in ("id", "mesas", "pares") and v not in ("", None, [], False))


def auditoria(linhas) -> list[dict]:
    return [{"quando": x["quando"], "acao": ACOES.get(x["acao"], x["acao"]),
             "detalhes": _detalhar(x["acao"], json.loads(x["detalhes"]))} for x in linhas]


def _formatar(modelo: str):
    def filtro(texto):
        try:
            return datetime.fromisoformat(texto).strftime(modelo)
        except (ValueError, TypeError):
            return texto or ""
    return filtro


FILTROS = {"pontos": formatar_pontos, "data": _formatar("%d/%m/%Y"),
           "quando": _formatar("%d/%m %H:%M:%S")}
GLOBAIS = {
    "RESULTADOS": NOMES_RESULTADO, "PLACAR": PLACAR, "POLITICAS": D.POLITICAS_FOLGA,
    "CRITERIOS": NOMES_CRITERIOS | {"pontos": "Pontuação", "sorteio": "Sorteio"},
    "SITUACOES_SOLVER": M.DESCRICAO_SITUACAO, "ORIGENS": M.DESCRICAO_ORIGEM,
}
