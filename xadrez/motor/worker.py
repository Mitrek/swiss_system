"""Processo separado do otimizador: lê um pedido JSON na entrada, responde JSON.

Rodar o CP-SAT fora do processo do site garante que nem um travamento nem uma
queda nativa da biblioteca derrubem a aplicação.
"""
from __future__ import annotations

import json
import sys


def executar(pedido: dict) -> dict:
    from . import planejador
    from .modelos import Estado
    op = pedido["op"]
    if op == "aquecer":
        return {"ok": planejador.solver is not None, "erro": planejador.ERRO_IMPORTACAO}
    estado = Estado.from_dict(pedido["estado"])
    kw = {"limite": pedido.get("limite", planejador.LIMITE_PADRAO),
          "trabalhadores": pedido.get("trabalhadores", 1)}
    if op == "gerar":
        return planejador.gerar(estado, **kw).to_dict()
    if op == "planejar":
        return planejador.planejar(estado, **kw).to_dict()
    if op == "manual":
        return planejador.verificar_manual(estado, pedido["rodada"], **kw).to_dict()
    if op == "alternativas":
        return planejador.alternativas(estado, pedido.get("pares_wo", ()), **kw)
    raise ValueError(f"Operação desconhecida: {op}")


def main() -> None:
    pedido = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    resposta = executar(pedido)
    sys.stdout.buffer.write(json.dumps(resposta).encode("utf-8"))


if __name__ == "__main__":
    main()
