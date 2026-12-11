"""Pasta `instance/`: torneios, torneio atual, demonstração, senha e chave."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from .banco import Banco, ErroBanco, slug


class Registro:
    def __init__(self, pasta: Path | str):
        self.pasta = Path(pasta)
        self.torneios = self.pasta / "torneios"
        self.torneios.mkdir(parents=True, exist_ok=True)
        (self.pasta / "demo").mkdir(exist_ok=True)

    # -- torneios -------------------------------------------------------------------
    def atual(self) -> Banco:
        """Torneio em uso; cria o primeiro automaticamente."""
        ponteiro = self.pasta / "atual.txt"
        if ponteiro.exists():
            alvo = self.torneios / ponteiro.read_text(encoding="utf-8").strip()
            if alvo.is_file():
                return Banco(alvo)
        existentes = sorted(self.torneios.glob("*.db"), key=lambda p: p.stat().st_mtime)
        if existentes:          # ponteiro perdido: usa o mais recente, nunca cria outro
            return self.abrir(existentes[-1].name)
        return self.novo({"nome": "1º Torneio de Xadrez do 10º BBM"})

    def listar(self) -> list[Path]:
        return sorted(self.torneios.glob("*.db"))

    def novo(self, config: dict) -> Banco:
        base = slug(config.get("nome") or "torneio")
        k, caminho = 1, self.torneios / f"{base}.db"
        while caminho.exists():
            k += 1
            caminho = self.torneios / f"{base}-{k}.db"
        b = Banco(caminho).criar(config)
        self.abrir(caminho.name)
        return b

    def abrir(self, nome: str) -> Banco:
        if nome not in {p.name for p in self.listar()}:
            raise ErroBanco("Torneio não encontrado.")
        _gravar(self.pasta / "atual.txt", nome)
        return Banco(self.torneios / nome)

    def demo(self) -> Banco:
        b = Banco(self.pasta / "demo" / "demo.db")
        return b if b.caminho.exists() else b.criar({"nome": "Torneio de demonstração"})

    # -- segredos --------------------------------------------------------------------
    @property
    def _arquivo_segredos(self) -> Path:
        return self.pasta / "segredos.json"

    def _segredos(self) -> dict:
        try:
            return json.loads(self._arquivo_segredos.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def chave_sessao(self) -> str:
        s = self._segredos()
        if "chave" not in s:
            s["chave"] = secrets.token_hex(32)
            _gravar(self._arquivo_segredos, json.dumps(s))
        return s["chave"]

    @property
    def tem_senha(self) -> bool:
        return "senha" in self._segredos()

    def definir_senha(self, senha: str) -> None:
        s = self._segredos()
        s["senha"] = generate_password_hash(senha)
        _gravar(self._arquivo_segredos, json.dumps(s))

    def conferir_senha(self, senha: str) -> bool:
        h = self._segredos().get("senha")
        return bool(h) and check_password_hash(h, senha)


def _gravar(caminho: Path, texto: str) -> None:
    """Gravação atômica: nunca deixa o arquivo pela metade."""
    tmp = caminho.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)
