"""Regras do AGENTS.md que podem ser verificadas automaticamente."""
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def modulos(importar: str) -> set[str]:
    codigo = f"import sys; {importar}; print(*sys.modules)"
    r = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, capture_output=True,
                       text=True, check=True)
    return set(r.stdout.split())


def test_site_nao_carrega_o_ortools():
    """Uma queda nativa do OR-Tools não pode derrubar o site."""
    m = modulos("import run, xadrez.web")
    assert "ortools" not in m and "xadrez.motor.planejador" not in m


def test_validador_independe_do_motor():
    assert not {x for x in modulos("import xadrez.validador") if x.startswith("xadrez.")} \
        - {"xadrez.validador"}


def test_conferencia_independe_da_classificacao():
    assert not {x for x in modulos("import xadrez.conferencia") if x.startswith("xadrez.")} \
        - {"xadrez.conferencia"}


def test_motor_independe_de_web_e_banco():
    m = modulos("import xadrez.motor.planejador, xadrez.simulador")
    assert "flask" not in m and "sqlite3" not in m
