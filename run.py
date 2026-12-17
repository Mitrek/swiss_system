"""Inicia o servidor.

    python run.py [--porta 8000] [--sem-navegador] [--redefinir-senha]
"""
from __future__ import annotations

import argparse
import getpass
import socket
import sys
import threading
import webbrowser

from xadrez.web import PASTA_PADRAO, criar_app


def enderecos() -> list[str]:
    ips = set()
    try:
        ips.update(x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:      # não envia nada: só descobre a interface de saída
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def porta_ocupada(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def preparar(app) -> None:
    """Em segundo plano: carrega o otimizador e confere o plano do torneio."""
    from xadrez.motor import cliente
    from xadrez.servicos import Gerenciador
    r = cliente.aquecer()
    if not r.get("ok"):
        print(f"\nATENÇÃO: o otimizador não carregou ({r.get('erro')}).\n"
              "O torneio pode continuar pelo plano de contingência e pelo solucionador reserva.\n")
    try:
        Gerenciador(app.registro.atual()).recuperar()
    except Exception as exc:
        app.logger.error("Falha ao conferir o plano na inicialização", exc_info=exc)


def main() -> int:
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Gerenciador de torneios de xadrez")
    ap.add_argument("--porta", type=int, default=8000)
    ap.add_argument("--dados", help=f"pasta dos dados (padrão: {PASTA_PADRAO})")
    ap.add_argument("--sem-navegador", action="store_true")
    ap.add_argument("--redefinir-senha", action="store_true")
    a = ap.parse_args()

    app = criar_app(a.dados)
    if a.redefinir_senha:
        senha = getpass.getpass("Nova senha administrativa: ")
        if len(senha) < 4 or senha != getpass.getpass("Repita a senha: "):
            print("Senhas diferentes ou com menos de 4 caracteres. Nada foi alterado.")
            return 1
        app.registro.definir_senha(senha)
        print("Senha alterada.")
        return 0
    if porta_ocupada(a.porta):
        print(f"A porta {a.porta} já está em uso. O sistema talvez já esteja aberto em "
              f"http://localhost:{a.porta}/admin\nPara usar outra: python run.py --porta 8001")
        return 1

    app.registro.atual()
    threading.Thread(target=preparar, args=(app,), daemon=True).start()
    local = f"http://localhost:{a.porta}"
    print("\n" + "=" * 62)
    print("  GERENCIADOR DE TORNEIOS DE XADREZ")
    print("=" * 62)
    print(f"  Administração (este computador):  {local}/admin")
    print(f"  Telão (este computador):          {local}/")
    for ip in enderecos():
        print(f"  Outros aparelhos da rede:         http://{ip}:{a.porta}/")
    for ip in enderecos():
        print(f"  Museu interativo (visitantes):    http://{ip}:{a.porta}/museu/")
    if not app.museu.disponivel:
        print("\n  ATENÇÃO: museu interativo indisponível "
              f"({'; '.join(app.museu.problemas) or 'nenhum desafio ativo'}).")
    print("\n  Mantenha esta janela aberta durante o torneio. Ctrl+C encerra.")
    print("=" * 62 + "\n", flush=True)
    if not a.sem_navegador:
        threading.Timer(1.5, webbrowser.open, [f"{local}/admin"]).start()

    from waitress import serve
    serve(app, host="0.0.0.0", port=a.porta, threads=12, ident=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
