"""Regras do jogo, pontuação e banco do museu.

O servidor é a única autoridade: guarda a sessão, mede o tempo, confere os lances e calcula
os pontos. O navegador só envia o lance pretendido.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import desafios as D

VERSAO_ESQUEMA = 1
SCHEMA = Path(__file__).with_name("schema.sql")


@dataclass(frozen=True)
class Pontuacao:
    """Todos os valores ajustáveis do jogo. Altere aqui; as rotas não mudam."""
    base: int = 1000                  # usada quando o desafio não define `pontos_base`
    bonus_maximo: int = 500           # resolvido no primeiro instante
    bonus_prazo_s: int = 120          # o bônus cai em linha reta até zero neste tempo
    erro: int = 100                   # desconto por tentativa errada, dentro da fase
    multiplicador: tuple[float, ...] = (1.0, 1.25, 1.5)   # dificuldades 1, 2 e 3
    erros_para_pular: int = 3         # a partir de quantos erros a fase pode ser pulada
    intervalo_lance_ms: int = 250     # freia lances automáticos em série
    expira_min: int = 180             # partida parada há mais tempo que isso é abandonada
    partidas_por_ip: int = 30         # partidas novas por aparelho…
    janela_ip_s: int = 600            # …nesta janela de tempo
    ranking: int = 10

    def bonus(self, tempo_ms: int) -> int:
        resta = max(0.0, 1 - tempo_ms / (self.bonus_prazo_s * 1000))
        return round(self.bonus_maximo * resta)

    def pontos(self, d: D.Desafio, tempo_ms: int, erros: int) -> tuple[int, int]:
        """(pontos da fase, bônus de velocidade). Nunca negativo."""
        bonus = self.bonus(tempo_ms)
        mult = self.multiplicador[d.dificuldade - 1]
        bruto = round(((d.pontos_base or self.base) + bonus) * mult)
        return max(0, bruto - self.erro * erros), bonus


PONTUACAO = Pontuacao()


class ErroMuseu(Exception):
    def __init__(self, mensagem: str, status: int = 409, codigo: str = "regra", **extra):
        super().__init__(mensagem)
        self.status, self.codigo, self.extra = status, codigo, extra


def normalizar_apelido(bruto) -> str:
    """Apelido de 1 a 16 caracteres: letras, algarismos, espaço e . _ - '"""
    if not isinstance(bruto, str):
        raise ErroMuseu("Digite um apelido.", 400, "apelido")
    s = " ".join(unicodedata.normalize("NFC", bruto).split()).upper()
    if not s:
        raise ErroMuseu("Digite um apelido.", 400, "apelido")
    if len(s) > 16:
        raise ErroMuseu("O apelido pode ter no máximo 16 caracteres.", 400, "apelido")
    if not all(c.isalnum() or c in " ._-'" for c in s):
        raise ErroMuseu("Use apenas letras, números, espaço e . _ - '", 400, "apelido")
    return s


class Limitador:
    """Limite de eventos por chave numa janela de tempo. Só em memória."""

    def __init__(self, maximo: int, janela_s: float, relogio=time.monotonic):
        self.maximo, self.janela, self.relogio = maximo, janela_s, relogio
        self._eventos: dict[str, deque] = {}
        self._trava = threading.Lock()

    def permitir(self, chave: str) -> bool:
        agora = self.relogio()
        with self._trava:
            fila = self._eventos.setdefault(chave, deque())
            while fila and fila[0] <= agora - self.janela:
                fila.popleft()
            if len(fila) >= self.maximo:
                return False
            fila.append(agora)
            if len(self._eventos) > 5000:          # não cresce sem limite
                self._eventos = {k: v for k, v in self._eventos.items() if v}
            return True


class Museu:
    def __init__(self, caminho: Path | str, arquivo: Path | str = D.ARQUIVO,
                 pontuacao: Pontuacao = PONTUACAO, relogio=None):
        self.caminho = Path(caminho)
        self.p = pontuacao
        self.relogio = relogio or (lambda: int(time.time() * 1000))
        self.desafios, self.problemas = D.carregar(arquivo)
        self.por_id = {d.id: d for d in self.desafios}
        self.limite_ip = Limitador(pontuacao.partidas_por_ip, pontuacao.janela_ip_s)
        self._pronto = False
        self._trava = threading.Lock()

    @property
    def disponivel(self) -> bool:
        return bool(self.desafios)

    # -- banco ---------------------------------------------------------------------------
    def _conectar(self) -> sqlite3.Connection:
        self._preparar()
        c = sqlite3.connect(self.caminho, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA synchronous = FULL")
        return c

    def _preparar(self) -> None:
        if self._pronto:
            return
        with self._trava:
            if self._pronto:
                return
            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.caminho, timeout=15)) as c:
                # WAL fica gravado no arquivo. Trocar o modo exige acesso exclusivo e não
                # espera o bloqueio: por isso só aqui, uma vez, e nunca a cada conexão.
                c.execute("PRAGMA journal_mode = WAL")
                versao = c.execute("PRAGMA user_version").fetchone()[0]
                if versao > VERSAO_ESQUEMA:
                    raise RuntimeError("museu.db é de uma versão mais nova do programa")
                c.executescript(SCHEMA.read_text(encoding="utf-8"))
                c.execute(f"PRAGMA user_version = {VERSAO_ESQUEMA}")
            self._pronto = True

    @contextmanager
    def transacao(self):
        """Escrita exclusiva: tudo ou nada. Serializa visitantes simultâneos."""
        with closing(self._conectar()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")

    @contextmanager
    def ler(self):
        with closing(self._conectar()) as c:
            c.execute("BEGIN")
            try:
                yield c
            finally:
                c.execute("ROLLBACK")

    # -- casos de uso ----------------------------------------------------------------------
    def iniciar(self, apelido) -> str:
        """Cria a sessão e devolve o seu identificador."""
        apelido = normalizar_apelido(apelido)
        if not self.disponivel:
            raise ErroMuseu("O museu interativo está indisponível.", 503, "indisponivel")
        agora = self.relogio()
        sid = secrets.token_urlsafe(18)
        with self.transacao() as c:
            # partidas largadas há mais de um dia não servem para nada
            c.execute("DELETE FROM sessao WHERE concluida_ms IS NULL AND ultimo_ms < ?",
                      (agora - 24 * 3600 * 1000,))
            c.execute("INSERT INTO sessao (id, apelido, desafios, criada_ms, fase_inicio_ms, "
                      "ultimo_ms) VALUES (?, ?, ?, ?, ?, ?)",
                      (sid, apelido, json.dumps([d.id for d in self.desafios]), agora, agora,
                       agora))
        return sid

    def estado(self, sid: str | None) -> dict | None:
        """Estado público da sessão, ou None se não existe ou foi abandonada."""
        if not sid:
            return None
        with self.ler() as c:
            linha = c.execute("SELECT * FROM sessao WHERE id = ?", (sid,)).fetchone()
            if linha is None or self._expirada(linha):
                return None
            return self._montar(c, linha)

    def lance(self, sid: str, fase, passo, uci) -> dict:
        fase, passo = _inteiro(fase), _inteiro(passo)
        agora = self.relogio()
        with self.transacao() as c:
            s = self._ativa(c, sid)
            lances = json.loads(s["lances"])
            if s["situacao"] != "jogando" or s["fase"] != fase or len(lances) != passo:
                raise ErroMuseu("O tabuleiro mudou. Atualizando…", 409, "sequencia",
                                estado=self._montar(c, s))
            if agora - s["ultimo_ms"] < self.p.intervalo_lance_ms:
                raise ErroMuseu("Devagar! Um lance de cada vez.", 429, "rapido")
            d = self._desafio(s)
            b = d.tabuleiro(lances)
            try:
                m = D.chess.Move.from_uci(str(uci))
            except (ValueError, TypeError):
                raise ErroMuseu("Lance inválido.", 400, "lance") from None
            if m not in b.legal_moves:
                raise ErroMuseu("Esse lance não é permitido pelas regras.", 400, "ilegal")
            san = b.san(m)
            no = d.no(lances)
            jogado = {"uci": m.uci(), "san": san}

            if san not in no:
                c.execute("UPDATE sessao SET fase_erros = fase_erros + 1, erros = erros + 1, "
                          "historico = historico || 'E', ultimo_ms = ? WHERE id = ?",
                          (agora, sid))
                s = c.execute("SELECT * FROM sessao WHERE id = ?", (sid,)).fetchone()
                return {"resultado": "errado", "lance": jogado, "desconto": self.p.erro,
                        "estado": self._montar(c, s)}

            b.push(m)
            lances.append(san)
            achados = (len(lances) + 1) // 2
            seguinte = no[san]
            if achados < d.exigidos and seguinte:
                resposta = next(iter(seguinte))
                rm = b.parse_san(resposta)
                lances.append(resposta)
                c.execute("UPDATE sessao SET lances = ?, ultimo_ms = ? WHERE id = ?",
                          (json.dumps(lances), agora, sid))
                s = c.execute("SELECT * FROM sessao WHERE id = ?", (sid,)).fetchone()
                return {"resultado": "correto", "lance": jogado,
                        "resposta": {"uci": rm.uci(), "san": resposta},
                        "estado": self._montar(c, s)}

            tempo = max(0, agora - s["fase_inicio_ms"])
            pontos, bonus = self.p.pontos(d, tempo, s["fase_erros"])
            c.execute("UPDATE sessao SET lances = ?, situacao = 'resolvido', "
                      "pontos = pontos + ?, resolvidos = resolvidos + 1, tempo_ms = tempo_ms + ?, "
                      "historico = historico || 'A', ultimo_ms = ? WHERE id = ?",
                      (json.dumps(lances), pontos, tempo, agora, sid))
            c.execute("INSERT INTO etapa VALUES (?, ?, ?, 'resolvido', ?, ?, ?, ?)",
                      (sid, fase, d.id, pontos, bonus, s["fase_erros"], tempo))
            s = c.execute("SELECT * FROM sessao WHERE id = ?", (sid,)).fetchone()
            return {"resultado": "resolvido", "lance": jogado, "pontos_fase": pontos,
                    "bonus": bonus, "estado": self._montar(c, s)}

    def proximo(self, sid: str, fase) -> dict:
        """Avança depois do acerto, ou pula a fase depois de erros suficientes.

        Depois da última fase, encerra a partida. O encerramento acontece uma única vez.
        """
        fase = _inteiro(fase)
        agora = self.relogio()
        with self.transacao() as c:
            s = self._ativa(c, sid)
            if s["fase"] != fase:
                raise ErroMuseu("Esta fase já ficou para trás.", 409, "sequencia",
                                estado=self._montar(c, s))
            if s["situacao"] == "jogando":
                if s["fase_erros"] < self.p.erros_para_pular:
                    raise ErroMuseu("Ainda não dá para pular: continue tentando!", 409, "pular")
                tempo = max(0, agora - s["fase_inicio_ms"])
                c.execute("UPDATE sessao SET tempo_ms = tempo_ms + ?, historico = historico || 'P' "
                          "WHERE id = ?", (tempo, sid))
                c.execute("INSERT INTO etapa VALUES (?, ?, ?, 'pulado', 0, 0, ?, ?)",
                          (sid, fase, self._desafio(s).id, s["fase_erros"], tempo))
            total = len(json.loads(s["desafios"]))
            if fase + 1 >= total:
                c.execute("UPDATE sessao SET situacao = 'concluida', concluida_ms = ?, "
                          "ultimo_ms = ? WHERE id = ? AND concluida_ms IS NULL",
                          (agora, agora, sid))
            else:
                c.execute("UPDATE sessao SET fase = fase + 1, lances = '[]', "
                          "situacao = 'jogando', fase_inicio_ms = ?, fase_erros = 0, "
                          "ultimo_ms = ? WHERE id = ?", (agora, agora, sid))
            s = c.execute("SELECT * FROM sessao WHERE id = ?", (sid,)).fetchone()
            return self._montar(c, s)

    def ranking(self, n: int | None = None) -> list[dict]:
        with self.ler() as c:
            return self._ranking(c, n or self.p.ranking)

    # -- auxiliares ------------------------------------------------------------------------
    def _expirada(self, s) -> bool:
        return s["concluida_ms"] is None and \
            self.relogio() - s["ultimo_ms"] > self.p.expira_min * 60 * 1000

    def _ativa(self, c, sid):
        s = c.execute("SELECT * FROM sessao WHERE id = ?", (sid or "",)).fetchone()
        if s is None or self._expirada(s):
            raise ErroMuseu("Partida não encontrada ou abandonada. Comece outra.", 410, "sessao")
        if s["concluida_ms"] is not None:
            raise ErroMuseu("Esta partida já terminou.", 409, "concluida",
                            estado=self._montar(c, s))
        return s

    def _desafio(self, s) -> D.Desafio:
        ident = json.loads(s["desafios"])[s["fase"]]
        if ident not in self.por_id:
            raise ErroMuseu("Os desafios foram atualizados. Comece outra partida.", 410, "sessao")
        return self.por_id[ident]

    @staticmethod
    def _ranking(c, n: int) -> list[dict]:
        linhas = c.execute(
            "SELECT apelido, pontos, tempo_ms, resolvidos, erros FROM sessao "
            "WHERE concluida_ms IS NOT NULL "
            "ORDER BY pontos DESC, tempo_ms, resolvidos DESC, concluida_ms, id LIMIT ?", (n,))
        return [{"posicao": k, **dict(x)} for k, x in enumerate(linhas, 1)]

    @staticmethod
    def _posicao(c, s) -> int:
        """Mesma ordem de `_ranking`."""
        return 1 + c.execute(
            "SELECT COUNT(*) FROM sessao WHERE concluida_ms IS NOT NULL AND ("
            " pontos > :p OR (pontos = :p AND (tempo_ms < :t OR (tempo_ms = :t AND ("
            " resolvidos > :r OR (resolvidos = :r AND (concluida_ms < :c OR"
            " (concluida_ms = :c AND id < :id))))))))",
            {"p": s["pontos"], "t": s["tempo_ms"], "r": s["resolvidos"],
             "c": s["concluida_ms"], "id": s["id"]}).fetchone()[0]

    def _montar(self, c, s) -> dict:
        agora = self.relogio()
        ids = json.loads(s["desafios"])
        jogando = s["situacao"] == "jogando"
        sessao = {
            "apelido": s["apelido"], "pontos": s["pontos"], "resolvidos": s["resolvidos"],
            "erros": s["erros"], "historico": s["historico"], "fase": s["fase"],
            "total": len(ids), "situacao": s["situacao"], "relogio": jogando,
            "tempo_ms": s["tempo_ms"] + (max(0, agora - s["fase_inicio_ms"]) if jogando else 0),
        }
        if s["situacao"] == "concluida":
            pos = self._posicao(c, s)
            return {"sessao": sessao, "desafio": None, "final": {
                "posicao": pos, "recorde": pos == 1, "top": pos <= self.p.ranking,
                "pontos": s["pontos"], "tempo_ms": s["tempo_ms"],
                "resolvidos": s["resolvidos"], "erros": s["erros"], "total": len(ids)}}

        d = self._desafio(s)
        lances = json.loads(s["lances"])
        b = d.tabuleiro(lances)
        ultimo = b.peek().uci() if b.move_stack else None
        desafio = d.publico() | {
            "fen": b.fen(), "lances": lances, "ultimo": ultimo,
            "xeque": D.chess.square_name(b.king(b.turn)) if b.is_check() else None,
            "legais": [m.uci() for m in b.legal_moves] if jogando else [],
            "achados": (len(lances) + 1) // 2, "erros": s["fase_erros"],
            "pode_pular": jogando and s["fase_erros"] >= self.p.erros_para_pular,
            "multiplicador": self.p.multiplicador[d.dificuldade - 1],
        }
        if s["situacao"] == "resolvido":
            linha = c.execute("SELECT pontos, bonus FROM etapa WHERE sessao = ? AND ordem = ?",
                              (s["id"], s["fase"])).fetchone()
            desafio |= {"revelado": d.revelar(), "pontos_fase": linha["pontos"],
                        "bonus": linha["bonus"]}
        return {"sessao": sessao, "desafio": desafio, "final": None}


def _inteiro(x) -> int:
    if isinstance(x, bool) or not isinstance(x, int):
        raise ErroMuseu("Pedido inválido.", 400, "pedido")
    return x
