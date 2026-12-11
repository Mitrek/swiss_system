"""Testes de integração por HTTP."""
import io
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from xadrez import conferencia, servicos, validador
from xadrez.motor import cliente, planejador
from xadrez.servicos import Gerenciador
from xadrez.web import criar_app

RAIZ = Path(__file__).resolve().parents[1]
PAGINAS = ["/admin/", "/admin/rodada", "/admin/classificacao", "/admin/participantes",
           "/admin/historico", "/admin/configuracoes"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(cliente, "gerar", lambda e, **k: planejador.gerar(e))
    monkeypatch.setattr(cliente, "planejar", lambda e, **k: planejador.planejar(e))
    monkeypatch.setattr(cliente, "verificar_manual",
                        lambda e, r, **k: planejador.verificar_manual(e, r))
    monkeypatch.setattr(cliente, "alternativas",
                        lambda e, wo=(), **k: planejador.alternativas(e, wo))
    return criar_app(tmp_path, TESTING=True, ATRASO_SENHA=0)


class Navegador:
    """Cliente que, como um navegador, envia o CSRF e segue redirecionamentos."""

    def __init__(self, app):
        self.app, self.c = app, app.test_client()

    @property
    def csrf(self):
        self.c.get("/entrar")
        with self.c.session_transaction() as s:
            return s.get("csrf", "")

    def ver(self, url, status=200):
        r = self.c.get(url, follow_redirects=True)
        assert r.status_code == status, (url, r.status_code)
        return r.get_data(as_text=True)

    def enviar(self, url, origem="/admin/", status=200, **dados):
        r = self.c.post(url, data={"csrf": self.csrf, **dados}, follow_redirects=True,
                        headers={"Referer": "http://localhost" + origem},
                        content_type="multipart/form-data")
        assert r.status_code == status, (url, r.status_code, r.get_data(as_text=True)[:500])
        return r.get_data(as_text=True)

    def json(self, url, corpo, csrf=True):
        return self.c.post(url, json=corpo, headers={"X-CSRF": self.csrf} if csrf else {})

    @property
    def g(self):
        return Gerenciador(self.app.registro.atual())

    def publicar(self):
        self.enviar("/admin/rodada/previa")
        f = self.g.foto()
        return self.enviar("/admin/rodada/confirmar", versao=f.versao,
                           numero=f.torneio.numero_proxima)

    def resultados(self, res="1-0"):
        for p in self.g.foto().torneio.rodada_atual.partidas:
            r = self.json(f"/admin/partida/{p.id}/resultado",
                          {"resultado": res, "revisao": p.revisao})
            assert r.status_code == 200, r.json


@pytest.fixture
def nav(app):
    n = Navegador(app)
    n.c.get("/primeiro-acesso")
    with n.c.session_transaction() as s:
        token = s["csrf"]
    r = n.c.post("/primeiro-acesso", data={"csrf": token, "senha": "bbm10", "repetir": "bbm10"})
    assert r.status_code == 302
    return n


@pytest.fixture
def cheio(nav):
    csv = "nome;rating\n" + "\n".join(f"Jogador {i:02d};{2000 - 10 * i}" for i in range(1, 13))
    nav.enviar("/admin/participantes/importar",
               arquivo=(io.BytesIO(csv.encode()), "p.csv"))
    assert len(nav.g.foto().torneio.ativos) == 12
    return nav


# --- acesso -----------------------------------------------------------------------------

def test_admin_exige_senha(app, nav):
    estranho = Navegador(app)
    for u in PAGINAS + ["/demo/admin/", "/admin/exportar/json"]:
        r = estranho.c.get(u)
        assert r.status_code == 302 and "/entrar" in r.location
    assert estranho.enviar("/entrar", senha="errada").count("Senha incorreta") == 1
    assert "Painel" in estranho.enviar("/entrar", senha="bbm10")
    estranho.enviar("/sair")
    assert estranho.c.get("/admin/").status_code == 302


def test_publico_nao_altera_nada(app, cheio):
    cheio.publicar()
    p = cheio.g.foto().torneio.rodada_atual.partidas[0]
    antes = cheio.g.foto()
    estranho = Navegador(app)
    r = estranho.json(f"/admin/partida/{p.id}/resultado", {"resultado": "0-1", "revisao": 0})
    assert r.status_code == 401
    for regra in app.url_map.iter_rules():
        if "POST" in regra.methods and regra.endpoint.split(".")[0] in ("admin", "demo_admin"):
            url = re.sub(r"<[^>]+>", "1", regra.rule)
            assert estranho.c.post(url, data={"csrf": estranho.csrf}).status_code == 401, url
    for u in ("/", "/api/estado", "/demo/", "/demo/api/estado"):
        assert estranho.c.post(u, data={"csrf": estranho.csrf}).status_code == 405
    assert cheio.g.foto() == antes


def test_csrf_obrigatorio(app, cheio):
    cheio.publicar()
    antes = cheio.g.foto()
    p = antes.torneio.rodada_atual.partidas[0]
    assert cheio.json(f"/admin/partida/{p.id}/resultado",
                      {"resultado": "1-0", "revisao": 0}, csrf=False).status_code == 400
    for regra in app.url_map.iter_rules():
        if "POST" in regra.methods:
            url = re.sub(r"<[^>]+>", "1", regra.rule)
            assert cheio.c.post(url, data={"csrf": "ç"}).status_code == 400, url
    assert cheio.g.foto() == antes


def test_senha_inicial_so_no_proprio_computador(app):
    c = app.test_client()
    r = c.get("/primeiro-acesso", environ_base={"REMOTE_ADDR": "192.168.0.50"})
    assert r.status_code == 403 and not app.registro.tem_senha


def test_senha_nao_pode_ser_recriada(app, nav):
    c = app.test_client()
    assert "/entrar" in c.get("/primeiro-acesso").location


@pytest.mark.parametrize("destino", ["//mal.com", "https://mal.com", "/\\mal.com"])
def test_redirecionamento_externo_bloqueado(app, nav, destino):
    n = Navegador(app)
    r = n.c.post("/entrar", data={"csrf": n.csrf, "senha": "bbm10", "proximo": destino})
    assert r.location == "/admin/"


# --- páginas ------------------------------------------------------------------------------

def test_todas_as_paginas_em_todos_os_estados(cheio):
    def visitar():
        for u in PAGINAS + ["/", "/demo/admin/", "/admin/participantes/1"]:
            cheio.ver(u)
        assert cheio.c.get("/api/estado").status_code == 200
        for tipo in ("json", "classificacao", "partidas", "jogadores"):
            assert cheio.c.get(f"/admin/exportar/{tipo}").status_code == 200
    visitar()
    cheio.ver("/admin/rodada/ajuste")
    cheio.enviar("/admin/rodada/previa")
    visitar()
    cheio.ver("/admin/rodada/ajuste")
    cheio.publicar()
    visitar()
    cheio.resultados()
    visitar()
    cheio.ver("/admin/rodada/alternativas")
    cheio.ver("/admin/participantes/999", 404)
    cheio.ver("/admin/nada", 404)


def test_configuracao_inicial_aparece(nav):
    x = nav.ver("/admin/configuracoes")
    for valor in ("1º Torneio de Xadrez do 10º BBM", "2026-12-18", "09:00", "11:20", "5+5"):
        assert f'value="{valor}"' in x


def test_nomes_sao_escapados(nav):
    nav.enviar("/admin/participantes", nome="<script>alert(1)</script>", rating="1")
    assert "<script>alert" not in nav.ver("/admin/participantes")


def test_sem_recursos_externos():
    """Offline: nenhum arquivo aponta para a internet."""
    for p in (RAIZ / "xadrez" / "web").rglob("*"):
        if p.suffix in (".html", ".css", ".js"):
            achados = re.findall(r"(?:src|href|url|@import)\W{1,3}(?:https?:)?//", p.read_text("utf-8"))
            assert not achados, p


# --- torneio completo ----------------------------------------------------------------------

def test_torneio_inteiro_por_http(app, cheio):
    tv = app.test_client()
    for n in range(1, 8):
        cheio.publicar()
        d = tv.get("/api/estado").json
        assert (d["estado"], d["rodada"], len(d["mesas"])) == ("andamento", n, 6)
        assert d["arbitro"] and d["substituto"] and d["folga"] is None
        for k, p in enumerate(cheio.g.foto().torneio.rodada_atual.partidas):
            r = cheio.json(f"/admin/partida/{p.id}/resultado",
                           {"resultado": ["1-0", "1/2", "0-1"][(k + n) % 3], "revisao": 0})
            assert r.status_code == 200
        t = cheio.g.foto().torneio
        assert validador.auditar_torneio(t) == []
        assert conferencia.conferir(t, servicos.calcular(t)) == []
    assert tv.get("/api/estado").json["estado"] == "encerrado"
    assert "Torneio encerrado" in cheio.ver("/admin/rodada")
    soma = sum(float(x["pontos"].replace(",", ".")) for x in
               tv.get("/api/estado").json["classificacao"])
    assert soma == 42                      # 7 rodadas x 6 mesas


def test_publico_etag(app, cheio):
    tv = app.test_client()
    r = tv.get("/api/estado")
    assert tv.get("/api/estado", headers={"If-None-Match": r.headers["ETag"]}).status_code == 304
    cheio.publicar()
    assert tv.get("/api/estado", headers={"If-None-Match": r.headers["ETag"]}).status_code == 200


def test_telao_mostra_rodadas_anteriores(app, cheio):
    tv = app.test_client()
    ao_vivo = {}
    for n in range(1, 5):
        cheio.publicar()
        assert tv.get(f"/api/rodada/{n}").status_code == 404        # a atual não é anterior
        for k, p in enumerate(cheio.g.foto().torneio.rodada_atual.partidas):
            cheio.json(f"/admin/partida/{p.id}/resultado",
                       {"resultado": ["1-0", "1/2", "0-1"][(k + n) % 3], "revisao": 0})
        ao_vivo[n] = tv.get("/api/estado").json
    cheio.enviar("/admin/participantes/5/situacao", situacao="desistente")
    for n in (1, 2, 3):
        d = tv.get(f"/api/rodada/{n}").json
        for campo in ("rodada", "mesas", "classificacao", "arbitro", "substituto", "folga"):
            assert d[campo] == ao_vivo[n][campo], (n, campo)
    for n in (0, 4, 99):
        assert tv.get(f"/api/rodada/{n}").status_code == 404
    assert app.test_client().get("/demo/api/rodada/1").status_code == 404
    # correção de resultado antigo aparece na rodada anterior
    p = cheio.g.foto().torneio.rodadas[0].partidas[0]
    cheio.json(f"/admin/partida/{p.id}/resultado",
               {"resultado": "WO-D", "revisao": p.revisao, "decisao": "manter"})
    assert tv.get("/api/rodada/1").json["mesas"][0]["resultado"] == "WO-D"


def test_previa_nao_vaza_para_o_telao(app, cheio):
    cheio.enviar("/admin/rodada/previa")
    d = app.test_client().get("/api/estado").json
    assert d["estado"] == "aguardando" and d["mesas"] == []


def test_impar_mostra_folga_e_arbitro(app, cheio):
    cheio.enviar("/admin/participantes/12/situacao", situacao="desistente")
    cheio.publicar()
    d = app.test_client().get("/api/estado").json
    assert d["folga"] == d["arbitro"] == "Jogador 01" and d["substituto"] == "Jogador 02"


# --- cliques duplicados e concorrência --------------------------------------------------------

def test_clique_duplo_em_confirmar(cheio):
    cheio.enviar("/admin/rodada/previa")
    v = cheio.g.foto().versao
    for _ in range(3):
        cheio.enviar("/admin/rodada/confirmar", versao=v, numero=1)
    assert len(cheio.g.foto().torneio.rodadas) == 1


def test_clique_duplo_em_resultado_e_conflito(cheio):
    cheio.publicar()
    p = cheio.g.foto().torneio.rodada_atual.partidas[0]
    url = f"/admin/partida/{p.id}/resultado"
    for _ in range(2):
        assert cheio.json(url, {"resultado": "1-0", "revisao": 0}).status_code == 200
    r = cheio.json(url, {"resultado": "0-1", "revisao": 0})
    assert r.status_code == 409 and "Outro aparelho" in r.json["erro"]


def test_requisicoes_simultaneas(app, cheio):
    cheio.enviar("/admin/rodada/previa")
    v, token = cheio.g.foto().versao, cheio.csrf
    cookie = cheio.c.get_cookie("torneio_xadrez").value
    status, barreira = [], threading.Barrier(10)

    def clicar():
        c = app.test_client()
        c.set_cookie("torneio_xadrez", cookie)
        barreira.wait()
        status.append(c.post("/admin/rodada/confirmar", data={
            "csrf": token, "versao": v, "numero": 1}).status_code)
    ts = [threading.Thread(target=clicar) for _ in range(10)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert status == [302] * 10
    t = cheio.g.foto().torneio
    assert len(t.rodadas) == 1 and len(t.rodada_atual.partidas) == 6


@pytest.mark.parametrize("corpo", [{}, [], {"resultado": "1-0"}, {"resultado": "9-9", "revisao": 0},
                                   {"resultado": ["x"], "revisao": 0},
                                   {"resultado": "1-0", "revisao": "0"}])
def test_resultado_malformado(cheio, corpo):
    cheio.publicar()
    assert cheio.json("/admin/partida/1/resultado", corpo).status_code in (400, 409)
    assert cheio.g.foto().torneio.rodada_atual.pendentes == 6


# --- correção, ajuste, backup --------------------------------------------------------------------

def test_correcao_pede_decisao(cheio):
    cheio.publicar()
    cheio.resultados()
    cheio.publicar()
    p = cheio.g.foto().torneio.rodadas[0].partidas[0]
    url = f"/admin/partida/{p.id}/resultado"
    r = cheio.json(url, {"resultado": "0-1", "revisao": p.revisao})
    assert r.status_code == 409 and r.json["codigo"] == "decisao" and r.json["pode_cancelar"]
    r = cheio.json(url, {"resultado": "0-1", "revisao": p.revisao, "decisao": "cancelar"})
    assert r.status_code == 200 and len(cheio.g.foto().torneio.rodadas) == 1


def test_ajuste_manual(cheio):
    cheio.enviar("/admin/rodada/ajuste", brancas=[str(i) for i in range(1, 12, 2)],
                 pretas=[str(i) for i in range(2, 13, 2)])
    f = cheio.g.foto()
    assert f.previa and f.previa["resultado"]["origem"] == "MANUAL"
    cheio.publicar()
    x = cheio.enviar("/admin/rodada/ajuste", origem="/admin/rodada/ajuste", brancas=["1"], pretas=["1"])
    assert "Conclua a rodada atual" in x                          # rodada em andamento


def test_ajuste_manual_invalido_explica(cheio):
    x = cheio.enviar("/admin/rodada/ajuste", brancas=["1"] * 6, pretas=["2"] * 6)
    assert "aparece 6 vezes" in x and cheio.g.foto().previa is None
    cheio.enviar("/admin/rodada/ajuste", brancas=["abc"], pretas=["2"])


def test_inviavel_leva_as_alternativas(nav):
    for i in range(6):
        nav.enviar("/admin/participantes", nome=f"J{i}", rating="1000")
    x = nav.enviar("/admin/rodada/previa")
    assert "Alternativas para continuar" in x and "Reduzir para 5 rodadas" in x
    nav.enviar("/admin/rodada/flexibilizar", tipo="reduzir_rodadas", novo_total="5",
               justificativa="poucos jogadores")
    nav.publicar()
    assert len(nav.g.foto().torneio.rodadas) == 1
    assert "Regra flexibilizada" in nav.ver("/admin/historico")


def test_backup_por_http(cheio):
    cheio.publicar()
    nome = cheio.g.banco.listar_backups()[0].name
    dados = cheio.c.get(f"/admin/backup/{nome}").data
    cheio.resultados()
    estado = cheio.g.foto().torneio
    cheio.enviar(f"/admin/backup/{nome}/restaurar", confirmacao="sim")
    assert cheio.g.foto().torneio == estado            # sem confirmação, nada muda
    cheio.enviar(f"/admin/backup/{nome}/restaurar", confirmacao="restaurar")
    assert cheio.g.foto().torneio.rodada_atual.pendentes == 6
    cheio.resultados()
    cheio.enviar("/admin/backup/importar", confirmacao="RESTAURAR",
                 arquivo=(io.BytesIO(b"lixo"), "x.db"))
    assert cheio.g.foto().torneio.rodada_atual.concluida
    cheio.enviar("/admin/backup/importar", confirmacao="RESTAURAR",
                 arquivo=(io.BytesIO(dados), "x.db"))
    assert cheio.g.foto().torneio.rodada_atual.pendentes == 6
    assert cheio.c.get("/admin/backup/..%2f..%2fsegredos.json").status_code == 404


def test_novo_torneio_preserva_o_anterior(app, cheio):
    cheio.enviar("/admin/torneios/novo", nome="2º Torneio")
    assert len(cheio.g.foto().torneio.jogadores) == 0
    assert len(app.registro.listar()) == 2
    antigo = next(p.name for p in app.registro.listar() if p != cheio.g.banco.caminho)
    cheio.enviar("/admin/torneios/abrir", arquivo=antigo)
    assert len(cheio.g.foto().torneio.jogadores) == 12


def test_demo_por_http(app, nav):
    nav.enviar("/demo/admin/reiniciar")
    for _ in range(3):
        nav.enviar("/demo/admin/passo")
    nav.enviar("/demo/admin/tudo")
    d = app.test_client().get("/demo/api/estado").json
    assert d["estado"] == "encerrado" and len(d["classificacao"]) == 12
    assert nav.g.foto().torneio.jogadores == {}        # torneio real intocado


# --- servidor de verdade ----------------------------------------------------------------------------

def test_servidor_real_sobrevive_a_queda(tmp_path):
    """Sobe o run.py, mata à força no meio do torneio e sobe de novo."""
    import http.cookiejar
    import json
    import urllib.parse
    porta = 8765

    def subir():
        p = subprocess.Popen([sys.executable, "run.py", "--porta", str(porta), "--dados",
                              str(tmp_path / "d"), "--sem-navegador"], cwd=RAIZ,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/estado", timeout=2)
                return p
            except OSError:
                time.sleep(0.2)
        p.kill()
        raise AssertionError("servidor não subiu")

    jar = http.cookiejar.CookieJar()
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    base = f"http://127.0.0.1:{porta}"

    def token():
        return re.search(r'name="csrf" content="(\w+)"',
                         web.open(base + "/entrar").read().decode()).group(1)

    def post(url, **d):
        return web.open(base + url, urllib.parse.urlencode({"csrf": token(), **d}).encode())

    def estado():
        return json.load(web.open(base + "/api/estado"))

    def publicar(numero):
        post("/admin/rodada/previa")
        v = json.load(web.open(base + "/admin/versao"))["versao"]
        post("/admin/rodada/confirmar", versao=v, numero=numero)

    def lancar():
        for m in estado()["mesas"]:
            if m["resultado"] is None:
                web.open(urllib.request.Request(
                    f"{base}/admin/partida/{m['id']}/resultado",
                    json.dumps({"resultado": "1-0", "revisao": m["revisao"]}).encode(),
                    {"Content-Type": "application/json", "X-CSRF": token()}))

    p = subir()
    try:
        web.open(base + "/primeiro-acesso")
        post("/primeiro-acesso", senha="bbm10", repetir="bbm10")
        for i in range(12):
            post("/admin/participantes", nome=f"J{i}", rating=1000 + i)
        for n in range(1, 8):
            publicar(n)
            antes = estado()
            p.kill()                          # queda de energia logo após publicar
            p.wait()
            p = subir()
            assert estado() == antes          # nada se perdeu; a sessão continua válida
            lancar()
            assert estado()["estado"] == ("encerrado" if n == 7 else "concluida")
    finally:
        p.kill()
        p.wait()


def test_segunda_instancia_e_recusada(tmp_path):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        r = subprocess.run([sys.executable, "run.py", "--porta", str(s.getsockname()[1]),
                            "--dados", str(tmp_path), "--sem-navegador"], cwd=RAIZ,
                           capture_output=True, timeout=60, env={**os.environ})
    assert r.returncode == 1 and "já está em uso" in r.stdout.decode("utf-8")
