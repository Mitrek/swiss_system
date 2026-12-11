"""Casos de uso do torneio: regras + transações. Não conhece Flask.

Padrão das operações demoradas: lê uma fotografia, calcula FORA da transação e só
grava se a versão do torneio não mudou nesse intervalo.
"""
from __future__ import annotations

import csv
import io
import random
import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass, replace

from . import dominio as D
from . import validador
from .arbitragem import designar, ordem_arbitros
from .classificacao import NOMES_CRITERIOS, calcular
from .dominio import Partida, Rodada, Torneio, par
from .estado import montar_estado
from .motor import cliente, modelos as M
from .motor.contingencia import ordenar_mesas
from .persistencia import banco as B
from .persistencia.banco import Banco

NOMES_RESULTADO = {
    D.BRANCAS: "1–0", D.EMPATE: "½–½", D.PRETAS: "0–1",
    D.WO_BRANCAS: "W.O. (vencem as brancas)", D.WO_PRETAS: "W.O. (vencem as pretas)",
    D.WO_DUPLO: "W.O. duplo (0–0)",
}
# uma trava por torneio: cálculos simultâneos esperam em vez de competir
_travas: dict[str, threading.Lock] = defaultdict(threading.Lock)


class ErroRegra(Exception):
    """Operação recusada; a mensagem é para o organizador."""

    def __init__(self, mensagem: str, codigo: str = "regra", **extra):
        super().__init__(mensagem)
        self.codigo, self.extra = codigo, extra


@dataclass
class Foto:
    config: dict
    torneio: Torneio
    previa: dict | None      # só se corresponder à versão atual

    @property
    def versao(self) -> int:
        return self.config["versao"]


class Gerenciador:
    def __init__(self, banco: Banco):
        self.banco = banco

    # ------------------------------------------------------------------ leitura
    def foto(self) -> Foto:
        with self.banco.ler() as c:
            return self._foto(c)

    @staticmethod
    def _foto(c) -> Foto:
        cfg = B.ler_config(c)
        previa = B.ler_previa(c)
        if previa and previa["versao"] != cfg["versao"]:
            previa = None
        return Foto(cfg, B.carregar(c), previa)

    @staticmethod
    def classificacao(t: Torneio):
        jogaram = {i for r in t.rodadas for i in r.participantes()}
        linhas = [x for x in calcular(t)
                  if t.jogadores[x.id].situacao == D.ATIVO or x.id in jogaram]
        for k, x in enumerate(linhas, 1):
            x.posicao = k
        return linhas

    def situacao_plano(self, f: Foto) -> dict:
        """Verificação ao vivo, feita pelo validador independente."""
        t = f.torneio
        restantes = t.total_rodadas - len(t.rodadas)
        if not t.rodadas:
            if len(t.ativos) < 2:
                return {"nivel": "neutro", "texto": "Aguardando participantes"}
            maximo = D.max_rodadas(len(t.ativos))
            if t.total_rodadas > maximo:
                return {"nivel": "erro", "texto":
                        f"Com {len(t.ativos)} jogadores cabem no máximo {maximo} rodadas "
                        "sem repetição"}
            return {"nivel": "neutro", "texto": "Será calculado ao gerar a 1ª rodada"}
        if restantes <= 0:
            return {"nivel": "ok", "texto": "Todas as rodadas já foram emparceiradas"}
        if not _erros_do_plano(t):
            return {"nivel": "ok", "texto": f"Garantido: {restantes} rodada(s) restante(s) "
                                            "com plano válido armazenado"}
        sit = f.config.get("plano_situacao")
        if sit == M.INVIAVEL:
            return {"nivel": "erro", "texto": "Inviável: não há como concluir sem repetir "
                                              "adversários. Veja as alternativas."}
        return {"nivel": "alerta", "texto": "Sem plano garantido para as próximas rodadas"
                + (f" ({M.DESCRICAO_SITUACAO[sit]})" if sit in M.DESCRICAO_SITUACAO else "")}

    # ------------------------------------------------------------- configuração
    def configurar(self, **dados) -> None:
        nomes = {"nome", "data", "horario", "encerramento", "ritmo", "total_rodadas",
                 "politica_folga", "criterios"}
        dados = {k: v for k, v in dados.items() if k in nomes}
        with self.banco.transacao() as c:
            f = self._foto(c)
            if "nome" in dados and not str(dados["nome"]).strip():
                raise ErroRegra("Informe o nome do torneio.")
            if "total_rodadas" in dados:
                n = dados["total_rodadas"]
                if not 1 <= n <= 30:
                    raise ErroRegra("A quantidade de rodadas deve ficar entre 1 e 30.")
                if n < len(f.torneio.rodadas):
                    raise ErroRegra(f"Já foram publicadas {len(f.torneio.rodadas)} rodadas.")
            if dados.get("politica_folga", D.FOLGA_MAX_UMA) not in D.POLITICAS_FOLGA:
                raise ErroRegra("Política de W.O. administrativo desconhecida.")
            if "criterios" in dados:
                cr = dados["criterios"]
                if len(set(cr)) != len(cr) or set(cr) - set(NOMES_CRITERIOS):
                    raise ErroRegra("Critérios de desempate inválidos.")
            mudou = {k: {"de": f.config.get(k), "para": v} for k, v in dados.items()
                     if f.config.get(k) != v}
            if not mudou:
                return
            for k in mudou:
                B.gravar_config(c, k, dados[k])
            B.nova_versao(c)
            B.auditar(c, "configuracao_alterada", **mudou)
        if {"total_rodadas", "politica_folga"} & set(mudou):
            self.atualizar_plano()

    # ------------------------------------------------------------- participantes
    def adicionar_jogador(self, nome: str, rating=0) -> int:
        nome, rating = _nome_valido(nome), _rating_valido(rating)
        with self.banco.transacao() as c:
            _recusar_nome_repetido(c, nome)
            novo = c.execute("INSERT INTO jogador (nome, rating) VALUES (?, ?)",
                             (nome, rating)).lastrowid
            B.nova_versao(c)
            B.auditar(c, "jogador_adicionado", id=novo, nome=nome, rating=rating)
            iniciado = _iniciado(c)
        if iniciado:
            self.atualizar_plano()
        return novo

    def editar_jogador(self, jid: int, nome: str, rating) -> None:
        nome, rating = _nome_valido(nome), _rating_valido(rating)
        with self.banco.transacao() as c:
            j = _jogador(c, jid)
            _recusar_nome_repetido(c, nome, exceto=jid)
            c.execute("UPDATE jogador SET nome = ?, rating = ? WHERE id = ?",
                      (nome, rating, jid))
            B.nova_versao(c)
            B.auditar(c, "jogador_editado", id=jid, de=[j["nome"], j["rating"]],
                      para=[nome, rating])

    def remover_jogador(self, jid: int) -> None:
        with self.banco.transacao() as c:
            j = _jogador(c, jid)
            f = self._foto(c)
            if any(jid in r.participantes() for r in f.torneio.rodadas):
                raise ErroRegra("Este jogador já participou de uma rodada. "
                                "Registre a desistência em vez de excluí-lo.")
            c.execute("DELETE FROM jogador WHERE id = ?", (jid,))
            B.nova_versao(c)
            B.auditar(c, "jogador_removido", id=jid, nome=j["nome"])
            iniciado = bool(f.torneio.rodadas)
        if iniciado:
            self.atualizar_plano()

    def mudar_situacao(self, jid: int, situacao: str, registrar_wo: bool = True) -> str:
        """Ativa, desativa ou registra desistência. Devolve aviso para o organizador."""
        if situacao not in (D.ATIVO, D.INATIVO, D.DESISTENTE):
            raise ErroRegra("Situação inválida.")
        aviso = ""
        with self.banco.transacao() as c:
            j = _jogador(c, jid)
            if j["situacao"] == situacao:
                return ""
            t = self._foto(c).torneio
            c.execute("UPDATE jogador SET situacao = ? WHERE id = ?", (situacao, jid))
            atual = t.rodada_atual
            pendente = None
            if atual and situacao != D.ATIVO:
                pendente = next((p for p in atual.partidas
                                 if jid in (p.brancas, p.pretas) and not p.resultado), None)
            if pendente and registrar_wo:
                outro = pendente.pretas if pendente.brancas == jid else pendente.brancas
                if t.jogadores[outro].situacao == D.DESISTENTE:
                    res = D.WO_DUPLO
                else:
                    res = D.WO_PRETAS if pendente.brancas == jid else D.WO_BRANCAS
                c.execute("UPDATE partida SET resultado = ?, revisao = revisao + 1 WHERE id = ?",
                          (res, pendente.id))
                aviso = f"A partida pendente da mesa {pendente.mesa} foi registrada como W.O."
            elif pendente:
                aviso = f"Atenção: a partida da mesa {pendente.mesa} continua pendente."
            B.nova_versao(c)
            B.auditar(c, "situacao_jogador", id=jid, nome=j["nome"], de=j["situacao"],
                      para=situacao, wo=bool(pendente and registrar_wo))
            iniciado = bool(t.rodadas)
        if iniciado:
            r = self.atualizar_plano()
            if r is not None and not r.ok:
                aviso += (" ATENÇÃO: com esta mudança não há plano garantido para as próximas "
                          "rodadas. Veja as alternativas na página da rodada.")
        return aviso.strip()

    def importar_csv(self, dados: bytes) -> dict:
        linhas = _ler_csv(dados)
        novos, ignorados = [], []
        with self.banco.transacao() as c:
            for n, (nome, rating) in enumerate(linhas, 1):
                try:
                    nome, rating = _nome_valido(nome), _rating_valido(rating)
                    _recusar_nome_repetido(c, nome)
                except ErroRegra as exc:
                    ignorados.append(f"Linha {n}: {exc}")
                    continue
                c.execute("INSERT INTO jogador (nome, rating) VALUES (?, ?)", (nome, rating))
                novos.append(nome)
            if novos:
                B.nova_versao(c)
                B.auditar(c, "csv_importado", novos=novos, ignorados=ignorados)
            iniciado = _iniciado(c)
        if novos and iniciado:
            self.atualizar_plano()
        return {"novos": novos, "ignorados": ignorados}

    # ----------------------------------------------------------------- planejamento
    def atualizar_plano(self) -> M.Resultado | None:
        """Nova verificação de viabilidade após mudança de elenco ou de regras."""
        with _travas[str(self.banco.caminho)]:
            for _ in range(4):
                f = self.foto()
                t = f.torneio
                if not t.rodadas or len(t.rodadas) >= t.total_rodadas:
                    with self.banco.transacao() as c:
                        c.execute("DELETE FROM plano")
                        B.gravar_config(c, "plano_situacao", "")
                    return None
                r = cliente.planejar(montar_estado(t))
                with self.banco.transacao() as c:
                    if B.ler_config(c)["versao"] != f.versao:
                        continue
                    B.gravar_plano(c, [r.rodada] + r.plano if r.ok else [], r.situacao,
                                   "; ".join(r.mensagens))
                return r
        return None

    def gerar_previa(self) -> M.Resultado:
        with _travas[str(self.banco.caminho)]:
            for _ in range(3):
                f = self.foto()
                _exigir_rodada_possivel(f.torneio)
                if f.previa:              # clique repetido: devolve a mesma prévia
                    return M.Resultado.from_dict(f.previa["resultado"])
                r = cliente.gerar(montar_estado(f.torneio))
                r.mensagens = [_com_nomes(m, f.torneio) for m in r.mensagens]
                if r.ok:
                    r.mensagens += _avisos_repeticao(f.torneio, r.rodada)
                if self._salvar_previa(f, r):
                    return r
        raise ErroRegra("O torneio foi alterado durante o cálculo. Tente de novo.", "conflito")

    def _salvar_previa(self, f: Foto, r: M.Resultado, **extra) -> bool:
        with self.banco.transacao() as c:
            if B.ler_config(c)["versao"] != f.versao:
                return False
            if r.ok:
                B.gravar_previa(c, {"resultado": r.to_dict(), **extra}, f.versao)
            else:
                B.gravar_previa(c, None)
                B.gravar_config(c, "plano_situacao", r.situacao)
                B.gravar_config(c, "plano_mensagem", "; ".join(r.mensagens))
                B.auditar(c, "emparceiramento_falhou", situacao=r.situacao,
                          mensagens=r.mensagens)
        return True

    def previa_manual(self, mesas, folga: int | None, justificativa: str = "",
                      autorizar_repeticao: bool = False,
                      autorizar_sem_garantia: bool = False) -> M.Resultado:
        """Ajuste manual. Restrição obrigatória só cede com autorização e justificativa."""
        with _travas[str(self.banco.caminho)]:
            f = self.foto()
            t = f.torneio
            _exigir_rodada_possivel(t)
            estado = montar_estado(t)
            mesas = [list(m) for m in mesas]
            repetidos = sorted({par(*m) for m in mesas} & t.pares_proibidos())
            if repetidos:
                nomes = "; ".join(f"{t.jogadores[a].nome} x {t.jogadores[b].nome}"
                                  for a, b in repetidos)
                if not autorizar_repeticao:
                    raise ErroRegra(f"Confronto repetido: {nomes}. A repetição exige "
                                    "autorização expressa.", "repeticao")
                _exigir_justificativa(justificativa)
                estado = replace(estado, proibidos=[p for p in estado.proibidos
                                                    if par(*p) not in repetidos])
            anterior = next((j.id for j in estado.jogadores if j.folga_anterior), None)
            erros = validador.validar_rodada(
                [j.id for j in estado.jogadores], mesas, folga, estado.proibidos,
                {j.id: j.folgas for j in estado.jogadores}, anterior, estado.politica_folga)
            if erros:
                raise ErroRegra(" ".join(_com_nomes(e, t) + "." for e in erros), "invalida")

            rodada = {"numero": estado.rodada, "mesas": ordenar_mesas(estado, mesas),
                      "folga": folga}
            # nas rodadas seguintes, o par repetido volta a ser proibido
            r = cliente.verificar_manual(estado, rodada)
            sem_garantia = not r.ok
            if sem_garantia:
                if not autorizar_sem_garantia:
                    raise ErroRegra(
                        "Os confrontos são válidos, mas não foi possível garantir as rodadas "
                        f"seguintes ({M.DESCRICAO_SITUACAO.get(r.situacao, r.situacao)}). "
                        "Confirmar assim exige autorização expressa.", "sem_garantia")
                _exigir_justificativa(justificativa)
                r = M.Resultado(r.situacao, M.ORIGEM_MANUAL, rodada, [], causa=r.situacao,
                                mensagens=["ATENÇÃO: rodada sem garantia de continuidade."])
            r.mensagens = [_com_nomes(m, t) for m in r.mensagens] + _avisos_repeticao(t, rodada)
            if not self._salvar_previa(f, r, autorizados=[list(p) for p in repetidos],
                                       sem_garantia=sem_garantia, justificativa=justificativa):
                raise ErroRegra("O torneio foi alterado. Tente de novo.", "conflito")
            return r

    def descartar_previa(self) -> None:
        with self.banco.transacao() as c:
            B.gravar_previa(c, None)

    def confirmar_rodada(self, versao: int, numero: int) -> bool:
        """Publica a prévia. Idempotente: o segundo clique devolve False."""
        with self.banco.transacao() as c:
            f = self._foto(c)
            t = f.torneio
            if len(t.rodadas) >= numero:
                return False                       # clique duplicado: já publicada
            if f.versao != versao or f.previa is None:
                raise ErroRegra("Esta prévia ficou desatualizada. Gere-a novamente.", "conflito")
            _exigir_rodada_possivel(t)
            r = M.Resultado.from_dict(f.previa["resultado"])
            autorizados = [tuple(p) for p in f.previa.get("autorizados", [])]
            sem_garantia = f.previa.get("sem_garantia", False)
            t.repeticoes_autorizadas += autorizados

            # última barreira: validação independente, dentro da transação
            erros = _validar_rodada(t, r.rodada, r.plano, sem_garantia)
            if r.rodada["numero"] != numero or numero != t.numero_proxima:
                erros.append("número de rodada inesperado")
            if erros:
                raise ErroRegra("A rodada foi recusada pelo validador: " + "; ".join(erros))

            for a, b in autorizados:
                c.execute("INSERT INTO repeticao_autorizada (a, b) VALUES (?, ?)", (a, b))
            arb, sub = designar(t.ativos, r.rodada["mesas"], r.rodada["folga"], t.pontos(),
                                t.semente, numero)
            B.gravar_rodada(c, Rodada(numero, [Partida(a, b) for a, b in r.rodada["mesas"]],
                                      r.rodada["folga"], arb, sub, r.origem or "",
                                      r.causa or r.situacao))
            B.gravar_plano(c, r.plano, r.situacao)
            B.gravar_previa(c, None)
            B.nova_versao(c)
            B.auditar(c, "rodada_confirmada", numero=numero, mesas=r.rodada["mesas"],
                      folga=r.rodada["folga"], origem=r.origem, situacao=r.situacao,
                      causa=r.causa, repeticoes_autorizadas=autorizados,
                      sem_garantia=sem_garantia,
                      justificativa=f.previa.get("justificativa", ""))
        self._backup(f"rodada {numero} confirmada")
        return True

    def cancelar_rodada(self, numero: int, justificativa: str = "") -> None:
        with self.banco.transacao() as c:
            t = self._foto(c).torneio
            if not t.rodadas or t.rodadas[-1].numero != numero:
                raise ErroRegra("Só é possível cancelar a última rodada publicada.", "conflito")
            self._cancelar(c, t, justificativa)
        self.recuperar()

    @staticmethod
    def _cancelar(c, t: Torneio, justificativa: str) -> None:
        r = t.rodadas[-1]
        if any(p.resultado for p in r.partidas):
            raise ErroRegra(f"A rodada {r.numero} já tem resultados e não pode ser cancelada.")
        # a rodada cancelada + o plano vigente continuam sendo um plano completo
        plano = [{"numero": r.numero, "mesas": [[p.brancas, p.pretas] for p in r.partidas],
                  "folga": r.folga}] + t.plano
        c.execute("DELETE FROM rodada WHERE numero = ?", (r.numero,))
        B.gravar_plano(c, plano, M.VALIDA)
        B.gravar_previa(c, None)
        B.nova_versao(c)
        B.auditar(c, "rodada_cancelada", numero=r.numero, mesas=plano[0]["mesas"],
                  folga=r.folga, justificativa=justificativa)

    # ---------------------------------------------------------------- resultados
    def lancar_resultado(self, partida_id: int, resultado: str | None, revisao: int,
                         decisao: str | None = None) -> dict:
        """Lança ou corrige um resultado.

        `revisao` é a que a tela exibia: se outro aparelho já alterou, recusa.
        Correção de rodada anterior exige `decisao`: 'manter' ou 'cancelar'.
        """
        if resultado is not None and not (isinstance(resultado, str) and resultado in D.PONTOS):
            raise ErroRegra("Resultado inválido.")
        with self.banco.transacao() as c:
            x = c.execute("SELECT * FROM partida WHERE id = ?", (partida_id,)).fetchone()
            if x is None:
                raise ErroRegra("Partida não encontrada.", "conflito")
            if x["resultado"] == resultado:
                return {"revisao": x["revisao"], "concluiu": False}    # clique repetido
            if x["revisao"] != revisao:
                raise ErroRegra("Outro aparelho já alterou este resultado. "
                                "Confira a tela atualizada.", "conflito")
            t = self._foto(c).torneio
            ultima = t.rodada_atual.numero
            if x["rodada"] < ultima:
                if resultado is None:
                    raise ErroRegra("Rodada anterior não pode voltar a ter resultado pendente.")
                pode_cancelar = (x["rodada"] == ultima - 1
                                 and not any(p.resultado for p in t.rodada_atual.partidas))
                if decisao is None:
                    raise ErroRegra(
                        f"A rodada {ultima} já foi publicada com base no resultado anterior. "
                        "Decida o que fazer.", "decisao", pode_cancelar=pode_cancelar,
                        rodada_publicada=ultima)
                if decisao == "cancelar":
                    if not pode_cancelar:
                        raise ErroRegra(f"A rodada {ultima} não pode mais ser cancelada.")
                    self._cancelar(c, t, "correção de resultado anterior")
                elif decisao != "manter":
                    raise ErroRegra("Decisão inválida.")
            c.execute("UPDATE partida SET resultado = ?, revisao = revisao + 1 WHERE id = ?",
                      (resultado, partida_id))
            B.gravar_previa(c, None)
            B.nova_versao(c)
            B.auditar(c, "resultado_corrigido" if x["resultado"] else "resultado_lancado",
                      rodada=x["rodada"], mesa=x["mesa"], de=x["resultado"], para=resultado,
                      decisao=decisao)
            depois = B.carregar(c)
            concluiu = depois.rodada_atual.concluida and x["rodada"] == len(depois.rodadas)
        if concluiu:
            self._backup(f"rodada {x['rodada']} concluida")
        return {"revisao": x["revisao"] + 1, "concluiu": concluiu}

    # --------------------------------------------------- situações excepcionais
    def alternativas(self) -> dict:
        t = self.foto().torneio
        wo = _pares_wo(t)
        alt = cliente.alternativas(montar_estado(t), wo)
        alt["pares_wo"] = [list(p) for p in wo]
        for x in alt.get("repeticoes", []):
            x["nomes"] = [t.jogadores[i].nome for i in x["par"]]
        return alt

    def flexibilizar(self, tipo: str, justificativa: str, novo_total: int | None = None,
                     pares=()) -> None:
        """Flexibilização expressamente autorizada; sempre registrada no histórico."""
        _exigir_justificativa(justificativa)
        if tipo == "reduzir_rodadas":
            with self.banco.transacao() as c:
                B.auditar(c, "flexibilizacao", tipo=tipo, novo_total=novo_total,
                          justificativa=justificativa)
            self.configurar(total_rodadas=int(novo_total))
            return
        if tipo == "relaxar_wo":
            with self.banco.transacao() as c:
                B.auditar(c, "flexibilizacao", tipo=tipo, justificativa=justificativa)
            self.configurar(politica_folga=D.FOLGA_LITERAL)
            return
        if tipo not in ("liberar_pares_wo", "repeticoes"):
            raise ErroRegra("Flexibilização desconhecida.")
        with self.banco.transacao() as c:
            t = self._foto(c).torneio
            if tipo == "liberar_pares_wo":
                pares = _pares_wo(t)
            pares = [par(int(a), int(b)) for a, b in pares]
            if not pares or any(i not in t.jogadores for p in pares for i in p):
                raise ErroRegra("Nenhum confronto a liberar.")
            c.executemany("INSERT INTO repeticao_autorizada (a, b) VALUES (?, ?)", pares)
            B.nova_versao(c)
            B.auditar(c, "flexibilizacao", tipo=tipo, pares=pares,
                      nomes=[[t.jogadores[i].nome for i in p] for p in pares],
                      justificativa=justificativa)
        self.atualizar_plano()

    # ------------------------------------------------------------------- exportação
    def exportar_json(self) -> dict:
        f = self.foto()
        t = f.torneio

        def nome(i):
            return t.jogadores[i].nome if i is not None else None
        cfg = {k: v for k, v in f.config.items() if not k.startswith("plano_")}
        with self.banco.ler() as c:
            historico = [dict(x) for x in c.execute("SELECT * FROM auditoria ORDER BY id")]
        return {
            "torneio": cfg,
            "jogadores": [vars(j) for j in t.jogadores.values()],
            "classificacao": [{"posicao": x.posicao, "nome": nome(x.id),
                               "pontos": x.pontos / 2, "buchholz_corte": x.buchholz_corte / 2,
                               "buchholz": x.buchholz / 2, "vitorias": x.vitorias,
                               "vitorias_pretas": x.vitorias_pretas, "empates": x.empates,
                               "derrotas": x.derrotas, "wo_administrativos": x.folgas}
                              for x in self.classificacao(t)],
            "rodadas": [{"numero": r.numero, "arbitro": nome(r.arbitro),
                         "substituto": nome(r.substituto), "wo_administrativo": nome(r.folga),
                         "origem": r.origem, "partidas": [
                             {"mesa": p.mesa, "brancas": nome(p.brancas),
                              "pretas": nome(p.pretas), "resultado": p.resultado}
                             for p in r.partidas]} for r in t.rodadas],
            "plano": t.plano,
            "auditoria": historico,
        }

    def exportar_csv(self, tipo: str) -> str:
        t = self.foto().torneio

        def nome(i):
            return _celula(t.jogadores[i].nome) if i is not None else ""

        def dec(meios):
            return f"{meios / 2:.1f}".replace(".", ",")
        saida = io.StringIO()
        w = csv.writer(saida, delimiter=";")        # padrão do Excel em português
        if tipo == "classificacao":
            w.writerow(["Posição", "Nome", "Rating", "Pontos", "Buchholz corte", "Buchholz",
                        "Vitórias", "Empates", "Derrotas", "Brancas", "Pretas", "W.O. adm.",
                        "Vitórias por W.O.", "Derrotas por W.O."])
            for x in self.classificacao(t):
                w.writerow([x.posicao, nome(x.id), t.jogadores[x.id].rating, dec(x.pontos),
                            dec(x.buchholz_corte), dec(x.buchholz), x.vitorias, x.empates,
                            x.derrotas, x.brancas, x.pretas, x.folgas, x.wo_ganhos,
                            x.wo_perdidos])
        elif tipo == "partidas":
            w.writerow(["Rodada", "Mesa", "Brancas", "Pretas", "Resultado", "Árbitro"])
            for r in t.rodadas:
                for p in r.partidas:
                    w.writerow([r.numero, p.mesa, nome(p.brancas), nome(p.pretas),
                                NOMES_RESULTADO.get(p.resultado, "Pendente"), nome(r.arbitro)])
                if r.folga is not None:
                    w.writerow([r.numero, "", nome(r.folga), "", "W.O. administrativo",
                                nome(r.arbitro)])
        elif tipo == "jogadores":
            w.writerow(["nome", "rating"])
            for j in t.jogadores.values():
                w.writerow([_celula(j.nome), j.rating])
        else:
            raise ErroRegra("Exportação desconhecida.")
        return "﻿" + saida.getvalue()          # BOM: acentos corretos no Excel

    # ---------------------------------------------------------- backup e recuperação
    def restaurar(self, origem) -> None:
        self.banco.restaurar(origem)
        self.recuperar()

    def _backup(self, motivo: str) -> None:
        """Backup automático: falhar aqui não pode impedir o torneio."""
        try:
            self.banco.backup(motivo)
        except (OSError, sqlite3.Error) as exc:
            with self.banco.transacao() as c:
                B.auditar(c, "backup_falhou", motivo=motivo, erro=str(exc))

    def recuperar(self) -> None:
        """Refaz o plano se ele faltar (ex.: queda antes de gravá-lo)."""
        t = self.foto().torneio
        if t.rodadas and len(t.rodadas) < t.total_rodadas and _erros_do_plano(t):
            self.atualizar_plano()


class Demonstracao(Gerenciador):
    """Torneio fictício, em arquivo separado do real."""
    JOGADORES = [("Ana Beatriz", 1980), ("Bruno Costa", 1890), ("Carla Dias", 1815),
                 ("Diego Alves", 1760), ("Elisa Rocha", 1690), ("Fábio Nunes", 1625),
                 ("Gabriela Lima", 1570), ("Heitor Souza", 1500), ("Isabela Melo", 1420),
                 ("João Pedro", 1350), ("Karen Silva", 1260), ("Lucas Prado", 1150)]

    def reiniciar(self) -> None:
        with self.banco.transacao() as c:
            for tabela in ("partida", "rodada", "plano", "previa", "repeticao_autorizada",
                           "jogador", "auditoria"):
                c.execute(f"DELETE FROM {tabela}")
            versao = B.ler_config(c)["versao"]
            for k, v in (B.CONFIG_INICIAL | {"nome": "Torneio de demonstração"}).items():
                B.gravar_config(c, k, v)
            B.gravar_config(c, "semente", random.randrange(2**31))
            B.gravar_config(c, "versao", versao + 1)
            c.executemany("INSERT INTO jogador (nome, rating) VALUES (?, ?)", self.JOGADORES)

    def simular_resultados(self) -> None:
        t = self.foto().torneio
        if not t.rodadas:
            raise ErroRegra("Gere uma rodada primeiro.")
        for p in t.rodada_atual.partidas:
            if p.resultado:
                continue
            dif = t.jogadores[p.pretas].rating - t.jogadores[p.brancas].rating
            chance = 1 / (1 + 10 ** (dif / 400))
            if random.random() < 0.2:
                res = D.EMPATE
            else:
                res = D.BRANCAS if random.random() < chance else D.PRETAS
            self.lancar_resultado(p.id, res, p.revisao)

    def simular_rodada(self) -> None:
        """Um passo: lança os resultados pendentes ou publica a próxima rodada."""
        t = self.foto().torneio
        if t.rodadas and not t.rodada_atual.concluida:
            self.simular_resultados()
            return
        r = self.gerar_previa()
        if not r.ok:
            raise ErroRegra("; ".join(r.mensagens))
        f = self.foto()
        self.confirmar_rodada(f.versao, f.torneio.numero_proxima)

    def simular_tudo(self) -> None:
        for _ in range(100):
            if self.foto().torneio.encerrado:
                return
            self.simular_rodada()


# ------------------------------------------------------------------------ auxiliares

def _iniciado(c) -> bool:
    return c.execute("SELECT 1 FROM rodada LIMIT 1").fetchone() is not None


def _jogador(c, jid: int):
    j = c.execute("SELECT * FROM jogador WHERE id = ?", (jid,)).fetchone()
    if j is None:
        raise ErroRegra("Participante não encontrado.")
    return j


def _recusar_nome_repetido(c, nome: str, exceto: int | None = None) -> None:
    # em Python, porque o NOCASE do SQLite não conhece letras acentuadas
    for x in c.execute("SELECT id, nome FROM jogador"):
        if x["id"] != exceto and x["nome"].casefold() == nome.casefold():
            raise ErroRegra(f"Já existe um participante chamado “{x['nome']}”.")


def _nome_valido(nome) -> str:
    nome = " ".join(str(nome or "").split())
    if not nome:
        raise ErroRegra("Informe o nome do participante.")
    if len(nome) > 80:
        raise ErroRegra("Nome muito longo (máximo de 80 caracteres).")
    return nome


def _rating_valido(valor) -> int:
    texto = str(valor if valor is not None else "").strip() or "0"
    if not re.fullmatch(r"[0-9]{1,4}", texto) or int(texto) > 4000:
        raise ErroRegra(f"Rating inválido: “{texto}”. Use um número entre 0 e 4000.")
    return int(texto)


def _ler_csv(dados: bytes) -> list[tuple[str, str]]:
    try:
        texto = dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = dados.decode("cp1252", "replace")      # CSV salvo pelo Excel
    linhas = [x for x in texto.splitlines() if x.strip()]
    if not linhas:
        raise ErroRegra("O arquivo CSV está vazio.")
    sep = max(";,\t", key=linhas[0].count)
    saida = [[x.strip() for x in r] for r in csv.reader(linhas, delimiter=sep)]
    saida = [r for r in saida if r]
    if saida and saida[0][0].casefold() in ("nome", "jogador", "participante", "name"):
        saida = saida[1:]
    return [(r[0], r[1] if len(r) > 1 else "0") for r in saida]


def _celula(texto: str) -> str:
    """Impede que um nome vire fórmula ao abrir o CSV no Excel."""
    return "'" + texto if texto[:1] in "=+-@" else texto


def _exigir_justificativa(texto: str) -> None:
    if len((texto or "").strip()) < 5:
        raise ErroRegra("Escreva a justificativa (ela ficará registrada no histórico).",
                        "justificativa")


def _exigir_rodada_possivel(t: Torneio) -> None:
    if t.rodadas and not t.rodada_atual.concluida:
        raise ErroRegra(f"Ainda há {t.rodada_atual.pendentes} resultado(s) pendente(s) "
                        f"na rodada {t.rodada_atual.numero}.")
    if len(t.rodadas) >= t.total_rodadas:
        raise ErroRegra("Todas as rodadas já foram disputadas.")
    if len(t.ativos) < 2:
        raise ErroRegra("São necessários ao menos dois participantes ativos.")


def _validar_rodada(t: Torneio, rodada: dict, plano: list[dict],
                    sem_garantia: bool = False) -> list[str]:
    sequencia = [rodada] + plano
    erros = validador.validar_sequencia(
        [j.id for j in t.ativos], sequencia, t.pares_proibidos(), dict(t.folgas()),
        t.rodada_atual.folga if t.rodada_atual else None, t.politica_folga)
    if not sem_garantia and len(sequencia) != t.total_rodadas - len(t.rodadas):
        erros.append("não há plano completo para as rodadas restantes")
    return erros


def _erros_do_plano(t: Torneio) -> list[str]:
    if len(t.rodadas) >= t.total_rodadas:
        return []
    if not t.plano:
        return ["sem plano"]
    return _validar_rodada(t, t.plano[0], t.plano[1:])


def _pares_wo(t: Torneio) -> list[tuple[int, int]]:
    """Pares emparceirados que não chegaram a jogar e seguem proibidos."""
    return sorted({par(p.brancas, p.pretas) for r in t.rodadas for p in r.partidas
                   if p.resultado and p.resultado not in D.RESULTADOS_JOGADOS}
                  & t.pares_proibidos())


def _avisos_repeticao(t: Torneio, rodada: dict) -> list[str]:
    ja = t.confrontos()
    return [f"ATENÇÃO: confronto repetido (autorizado): {t.jogadores[a].nome} x "
            f"{t.jogadores[b].nome}" for a, b in rodada["mesas"] if ja[par(a, b)]]


def _com_nomes(mensagem: str, t: Torneio) -> str:
    """Troca os números internos dos jogadores pelos nomes."""
    def troca(m):
        j = t.jogadores.get(int(m.group(2)))
        return f"{m.group(1)}{j.nome}" if j else m.group(0)
    mensagem = re.sub(r"\b([Jj]ogador )(\d+)\b", troca, mensagem)
    return re.sub(r"(repetido: |\bx )(\d+)\b", troca, mensagem)


def ordem_de_arbitragem(t: Torneio) -> list[int]:
    return ordem_arbitros(t.ativos, t.pontos(), t.semente, len(t.rodadas))
