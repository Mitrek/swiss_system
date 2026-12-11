"""Acesso ao SQLite: conexão, transações, carga do torneio e backups."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from ..dominio import CRITERIOS_PADRAO, FOLGA_MAX_UMA, Jogador, Partida, Rodada, Torneio

VERSAO_ESQUEMA = 1
SCHEMA = Path(__file__).with_name("schema.sql")
MAX_BACKUPS = 60

CONFIG_INICIAL = {
    "nome": "1º Torneio de Xadrez do 10º BBM",
    "data": "2026-12-18",
    "horario": "09:00",
    "encerramento": "11:20",
    "ritmo": "5+5",
    "total_rodadas": 7,
    "politica_folga": FOLGA_MAX_UMA,
    "criterios": CRITERIOS_PADRAO,
    "plano_situacao": "",
    "plano_mensagem": "",
}


class ErroBanco(Exception):
    pass


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def slug(nome: str) -> str:
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60] or "torneio"


class Banco:
    """Um arquivo SQLite = um torneio."""

    def __init__(self, caminho: Path | str):
        self.caminho = Path(caminho)

    # -- conexões ------------------------------------------------------------------
    def conectar(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.caminho, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA journal_mode = WAL")
        c.execute("PRAGMA synchronous = FULL")   # resiste a queda de energia
        return c

    @contextmanager
    def ler(self):
        with closing(self.conectar()) as c:
            c.execute("BEGIN")       # fotografia consistente
            try:
                yield c
            finally:
                c.execute("ROLLBACK")

    @contextmanager
    def transacao(self):
        """Escrita exclusiva: tudo ou nada."""
        with closing(self.conectar()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")

    def criar(self, config: dict | None = None, semente: int | None = None) -> "Banco":
        if self.caminho.exists():
            raise ErroBanco(f"Já existe um torneio em {self.caminho.name}")
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.conectar()) as c:
            c.executescript(SCHEMA.read_text(encoding="utf-8"))
            c.execute(f"PRAGMA user_version = {VERSAO_ESQUEMA}")
        dados = CONFIG_INICIAL | (config or {})
        dados["semente"] = semente if semente is not None else int.from_bytes(os.urandom(4), "big")
        dados["versao"] = 1
        with self.transacao() as c:
            for k, v in dados.items():
                gravar_config(c, k, v)
            auditar(c, "torneio_criado", nome=dados["nome"])
        return self

    # -- backup ----------------------------------------------------------------------
    @property
    def pasta_backups(self) -> Path:
        return self.caminho.parent / "backups" / self.caminho.stem

    def backup(self, motivo: str) -> Path:
        self.pasta_backups.mkdir(parents=True, exist_ok=True)
        carimbo = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        destino = self.pasta_backups / f"{carimbo}_{slug(motivo)}.db"
        with closing(self.conectar()) as origem, closing(sqlite3.connect(destino)) as alvo:
            origem.backup(alvo)
            # arquivo único, sem -wal ao lado, para poder ser copiado
            alvo.execute("PRAGMA journal_mode = DELETE")
        antigos = sorted(self.pasta_backups.glob("*.db"))[:-MAX_BACKUPS]
        for a in antigos:
            a.unlink(missing_ok=True)
        return destino

    def listar_backups(self) -> list[Path]:
        return sorted(self.pasta_backups.glob("*.db"), reverse=True)

    def restaurar(self, origem: Path) -> None:
        """Substitui o conteúdo atual, salvando-o antes. Valida o arquivo de origem."""
        verificar_arquivo(origem)
        with self.ler() as c:
            versao_atual = int(ler_config(c)["versao"])
        self.backup("antes de restaurar")
        with closing(sqlite3.connect(origem)) as src, closing(self.conectar()) as dst:
            src.backup(dst)
        with self.transacao() as c:
            # versão sempre crescente: telas e prévias abertas ficam obsoletas
            v = max(versao_atual, int(ler_config(c)["versao"])) + 1
            gravar_config(c, "versao", v)
            c.execute("DELETE FROM previa")
            auditar(c, "backup_restaurado", arquivo=Path(origem).name)


def verificar_arquivo(caminho: Path) -> None:
    """Recusa arquivos corrompidos ou que não sejam de um torneio."""
    if not Path(caminho).is_file():
        raise ErroBanco("Arquivo de backup não encontrado.")
    try:
        with closing(sqlite3.connect(caminho)) as c:
            c.row_factory = sqlite3.Row
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ErroBanco("O arquivo de backup está corrompido.")
            if c.execute("PRAGMA user_version").fetchone()[0] != VERSAO_ESQUEMA:
                raise ErroBanco("O arquivo não é um backup compatível deste sistema.")
            carregar(c)
    except (sqlite3.DatabaseError, KeyError, ValueError, TypeError) as exc:
        raise ErroBanco(f"Arquivo de backup inválido: {exc}") from exc


# --- leitura e gravação -------------------------------------------------------------

def ler_config(c) -> dict:
    return {r["chave"]: json.loads(r["valor"]) for r in c.execute("SELECT * FROM config")}


def gravar_config(c, chave: str, valor) -> None:
    c.execute("INSERT INTO config VALUES (?, ?) ON CONFLICT (chave) DO UPDATE "
              "SET valor = excluded.valor", (chave, json.dumps(valor, ensure_ascii=False)))


def nova_versao(c) -> int:
    """Toda alteração incrementa a versão: invalida prévias e atualiza as telas."""
    v = int(ler_config(c)["versao"]) + 1
    gravar_config(c, "versao", v)
    return v


def auditar(c, acao: str, **detalhes) -> None:
    c.execute("INSERT INTO auditoria (quando, acao, detalhes) VALUES (?, ?, ?)",
              (agora(), acao, json.dumps(detalhes, ensure_ascii=False)))


def carregar(c) -> Torneio:
    cfg = ler_config(c)
    t = Torneio(total_rodadas=cfg["total_rodadas"], semente=cfg["semente"],
                politica_folga=cfg["politica_folga"], criterios=cfg["criterios"])
    for j in c.execute("SELECT * FROM jogador ORDER BY id"):
        t.jogadores[j["id"]] = Jogador(j["id"], j["nome"], j["rating"], j["situacao"])
    for r in c.execute("SELECT * FROM rodada ORDER BY numero"):
        t.rodadas.append(Rodada(r["numero"], [], r["folga"], r["arbitro"], r["substituto"],
                                r["origem"], r["situacao_solver"]))
    por_numero = {r.numero: r for r in t.rodadas}
    for p in c.execute("SELECT * FROM partida ORDER BY rodada, mesa"):
        por_numero[p["rodada"]].partidas.append(
            Partida(p["brancas"], p["pretas"], p["resultado"], p["mesa"], p["id"], p["revisao"]))
    t.plano = [{"numero": x["numero"], "mesas": json.loads(x["mesas"]), "folga": x["folga"]}
               for x in c.execute("SELECT * FROM plano ORDER BY numero")]
    t.repeticoes_autorizadas = [(x["a"], x["b"]) for x in
                                c.execute("SELECT a, b FROM repeticao_autorizada ORDER BY id")]
    return t


def gravar_plano(c, rodadas: list[dict], situacao: str, mensagem: str = "") -> None:
    c.execute("DELETE FROM plano")
    c.executemany("INSERT INTO plano VALUES (?, ?, ?)",
                  [(r["numero"], r["folga"], json.dumps(r["mesas"])) for r in rodadas])
    gravar_config(c, "plano_situacao", situacao)
    gravar_config(c, "plano_mensagem", mensagem)


def gravar_rodada(c, r: Rodada) -> None:
    c.execute("INSERT INTO rodada VALUES (?, ?, ?, ?, ?, ?, ?)",
              (r.numero, r.folga, r.arbitro, r.substituto, r.origem, r.situacao_solver, agora()))
    c.executemany("INSERT INTO partida (rodada, mesa, brancas, pretas) VALUES (?, ?, ?, ?)",
                  [(r.numero, k, p.brancas, p.pretas) for k, p in enumerate(r.partidas, 1)])


def gravar_previa(c, dados: dict | None, versao: int = 0) -> None:
    c.execute("DELETE FROM previa")
    if dados is not None:
        c.execute("INSERT INTO previa VALUES (1, ?, ?)",
                  (versao, json.dumps(dados, ensure_ascii=False)))


def ler_previa(c) -> dict | None:
    x = c.execute("SELECT versao, dados FROM previa").fetchone()
    return {"versao": x["versao"], **json.loads(x["dados"])} if x else None
