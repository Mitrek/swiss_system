"""Chama o worker com tempo limite rígido. Nunca lança exceção nem trava."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from . import modelos as M
from .contingencia import recorrer
from .modelos import Estado, Resultado

RAIZ = Path(__file__).resolve().parents[2]
LIMITE = 8.0
# margem para o import do OR-Tools a frio (≈10 s logo após ligar o computador)
MARGEM = 25.0
TRABALHADORES = min(8, os.cpu_count() or 1)


class FalhaWorker(Exception):
    def __init__(self, situacao: str, mensagem: str):
        super().__init__(mensagem)
        self.situacao = situacao


def _chamar(pedido: dict, prazo: float) -> dict:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run([sys.executable, "-m", "xadrez.motor.worker"],
                           input=json.dumps(pedido).encode("utf-8"),
                           capture_output=True, timeout=prazo, cwd=RAIZ, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise FalhaWorker(M.TEMPO_ESGOTADO,
                          f"O processo do otimizador não respondeu em {prazo:.0f} s.")
    except OSError as exc:
        raise FalhaWorker(M.ERRO, f"Não foi possível iniciar o otimizador: {exc}")
    if p.returncode:
        erro = p.stderr.decode("utf-8", "replace").strip()[-600:]
        raise FalhaWorker(M.ERRO, f"O otimizador terminou com erro {p.returncode}. {erro}")
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise FalhaWorker(M.ERRO, "Resposta ilegível do otimizador.")


def _pedir(op: str, estado: Estado, limite: float, margem: float, **extra) -> Resultado:
    pedido = {"op": op, "estado": estado.to_dict(), "limite": limite,
              "trabalhadores": TRABALHADORES, **extra}
    # além do CP-SAT, o worker pode gastar até 5 s no solucionador reserva
    return Resultado.from_dict(_chamar(pedido, limite + 5 + margem))


def _local(estado: Estado, exc: FalhaWorker) -> Resultado:
    """Worker indisponível: plano armazenado ou reserva em Python puro, neste processo."""
    return recorrer(estado, exc.situacao, [str(exc)], 4.0)


def gerar(estado: Estado, limite: float = LIMITE, margem: float = MARGEM) -> Resultado:
    try:
        return _pedir("gerar", estado, limite, margem)
    except FalhaWorker as exc:
        return _local(estado, exc)


def planejar(estado: Estado, limite: float = LIMITE, margem: float = MARGEM) -> Resultado:
    try:
        return _pedir("planejar", estado, limite, margem)
    except FalhaWorker as exc:
        return _local(estado, exc)


def verificar_manual(estado: Estado, rodada: dict, limite: float = LIMITE,
                     margem: float = MARGEM) -> Resultado:
    try:
        return _pedir("manual", estado, limite, margem, rodada=rodada)
    except FalhaWorker as exc:
        return Resultado(exc.situacao, M.ORIGEM_MANUAL, mensagens=[str(exc)])


def alternativas(estado: Estado, pares_wo=(), limite: float = 12.0,
                 margem: float = MARGEM) -> dict:
    pedido = {"op": "alternativas", "estado": estado.to_dict(), "limite": limite,
              "trabalhadores": TRABALHADORES, "pares_wo": [list(p) for p in pares_wo]}
    try:
        return _chamar(pedido, limite + margem)
    except FalhaWorker as exc:
        return {"erro": str(exc)}


def aquecer() -> dict:
    """Carrega o OR-Tools uma vez, para que a 1ª geração não pague o import a frio."""
    try:
        return _chamar({"op": "aquecer"}, 90)
    except FalhaWorker as exc:
        return {"ok": False, "erro": str(exc)}
