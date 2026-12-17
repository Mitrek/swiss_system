"""Museu interativo (Chess Arcade): regras, pontuação, ranking, segurança e isolamento."""
import json
import re
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path

import chess
import pytest

from xadrez.museu import desafios as D
from xadrez.museu.servico import PONTUACAO, ErroMuseu, Museu, normalizar_apelido
from xadrez.servicos import Gerenciador
from xadrez.web import criar_app

RAIZ = Path(__file__).resolve().parents[1]
API = "/museu/api/"


class Relogio:
    def __init__(self, ms=1_000_000):
        self.ms = ms

    def __call__(self):
        return self.ms

    def andar(self, s):
        self.ms += int(s * 1000)


@pytest.fixture
def app(tmp_path):
    a = criar_app(tmp_path, TESTING=True, ATRASO_SENHA=0)
    a.museu.p = replace(a.museu.p, intervalo_lance_ms=0)
    return a


@pytest.fixture
def relogio(app):
    r = Relogio()
    app.museu.relogio = r
    return r


class Visitante:
    """Um celular: cookie próprio e token CSRF tirado da página, como no navegador."""

    def __init__(self, app):
        self.app, self.c = app, app.test_client()
        html = self.c.get("/museu/").get_data(as_text=True)
        self.csrf = re.search(r'name="csrf" content="(\w+)"', html).group(1)

    def post(self, rota, corpo=None, csrf=True):
        return self.c.post(API + rota, json=corpo if corpo is not None else {},
                           headers={"X-CSRF": self.csrf} if csrf else {})

    def iniciar(self, apelido="TESTE"):
        r = self.post("iniciar", {"apelido": apelido})
        assert r.status_code == 200, r.json
        return r.json["estado"]

    def estado(self):
        return self.c.get(API + "estado").json["estado"]

    def lance(self, e, uci):
        return self.post("lance", {"fase": e["sessao"]["fase"],
                                   "passo": len(e["desafio"]["lances"]), "uci": uci})

    def proximo(self, e):
        return self.post("proximo", {"fase": e["sessao"]["fase"]})


def certo(museu: Museu, e) -> str:
    """O lance esperado, tirado do cadastro (o teste sabe a resposta; o cliente não)."""
    d = museu.por_id[e["desafio"]["id"]]
    b = d.tabuleiro(e["desafio"]["lances"])
    return b.parse_san(next(iter(d.no(e["desafio"]["lances"])))).uci()


def errado(museu: Museu, e) -> str:
    d = museu.por_id[e["desafio"]["id"]]
    aceitos = set(d.no(e["desafio"]["lances"]))
    b = d.tabuleiro(e["desafio"]["lances"])
    return next(m.uci() for m in b.legal_moves if b.san(m) not in aceitos)


def resolver_fase(v: Visitante, e, erros=0, relogio=None, segundos=0):
    for _ in range(erros):
        r = v.lance(e, errado(v.app.museu, e))
        assert r.json["resultado"] == "errado"
        e = r.json["estado"]
    if relogio:
        relogio.andar(segundos)
    while True:
        r = v.lance(e, certo(v.app.museu, e))
        assert r.status_code == 200, r.json
        e = r.json["estado"]
        if r.json["resultado"] == "resolvido":
            return r.json
        assert r.json["resultado"] == "correto"


def jogar_tudo(v: Visitante, apelido="TESTE"):
    e = v.iniciar(apelido)
    while e["sessao"]["situacao"] != "concluida":
        resolver_fase(v, e)
        e = v.proximo(v.estado()).json["estado"]
    return e


# --- cadastro ------------------------------------------------------------------------------

def test_cadastro_valido_e_completo():
    validos, problemas = D.carregar()
    assert problemas == []
    assert [d.id for d in validos] == [
        "einstein_oppenheimer", "napoleao_bertrand", "che_guevara_ortega", "machado_pradez",
        "machado_problema_1877", "alan_turing_glennie"]
    for d in validos:
        assert chess.Board(d.fen).turn == D.LADOS[d.lado]
        assert d.revelar()["variantes"][0].replace(".", "").split()   # numeração gerada


def test_mate_em_dois_de_machado():
    d = {x.id: x for x in D.carregar()[0]}["machado_problema_1877"]
    b = chess.Board(d.fen)
    chaves = []
    for m in list(b.legal_moves):        # busca exaustiva: só 1.Bb5 força mate em dois
        b.push(m)
        if b.legal_moves.count() and all(_mate_em_um(b, x) for x in list(b.legal_moves)):
            chaves.append(m)
        b.pop()
    assert [chess.Board(d.fen).san(m) for m in chaves] == ["Bb5"] == list(d.solucao)
    r = d.revelar()
    assert r["mate"] and len(r["variantes"]) == 6 and "1. Bb5 Kd8 2. Kf7#" in r["variantes"]
    assert chess.Board(r["demonstracao"][-1]["fen"]).is_checkmate()


def _mate_em_um(b, defesa):
    b.push(defesa)
    ok = any(_da_mate(b, m) for m in list(b.legal_moves))
    b.pop()
    return ok


def _da_mate(b, m):
    b.push(m)
    r = b.is_checkmate()
    b.pop()
    return r


def test_desafio_invalido_fica_desativado(tmp_path):
    dados = json.loads(D.ARQUIVO.read_text(encoding="utf-8"))
    dados["desafios"][0]["solucao"] = {"Ra8": {}}               # lance ilegal na posição
    dados["desafios"][1]["fen"] = dados["desafios"][2]["fen"]   # lado não confere
    dados["desafios"][2]["ativo"] = False                        # desativado à espera de conferência
    arq = tmp_path / "d.json"
    arq.write_text(json.dumps(dados), encoding="utf-8")
    validos, problemas = D.carregar(arq)
    assert [d.id for d in validos] == ["machado_pradez", "machado_problema_1877",
                                       "alan_turing_glennie"]
    assert len(problemas) == 2 and "einstein" in problemas[0]


@pytest.mark.parametrize("indice, solucao", [
    (5, {"Rd8+": {}}),                    # SAN fora da forma canônica (não é xeque)
    (0, {"Qxh7": {}}),                    # legal, mas a linha acaba antes dos 2 lances exigidos
    (0, {"Nxg6": {"hxg6": {}}}),          # termina na vez do adversário
])
def test_arvore_incompleta_ou_fora_do_padrao_e_recusada(tmp_path, indice, solucao):
    dados = json.loads(D.ARQUIVO.read_text(encoding="utf-8"))
    dados["desafios"] = [dict(dados["desafios"][indice], solucao=solucao)]
    arq = tmp_path / "d.json"
    arq.write_text(json.dumps(dados), encoding="utf-8")
    validos, problemas = D.carregar(arq)
    assert validos == [] and len(problemas) == 1


# --- acesso e segurança ----------------------------------------------------------------------

def test_museu_publico_sem_senha(app):
    c = app.test_client()
    html = c.get("/museu/").get_data(as_text=True)
    assert "CHESS" in html and "START GAME" in html and "TOP 10" in html
    assert "/admin" not in html
    assert c.get("/museu/api/ranking").status_code == 200
    assert c.get("/museu/api/estado").json == {"estado": None}


def test_csrf_nas_escritas(app):
    v = Visitante(app)
    for rota in ("iniciar", "lance", "proximo", "sair"):
        assert v.post(rota, {"apelido": "X"}, csrf=False).status_code == 400, rota
        r = v.c.post(API + rota, json={"apelido": "X"}, headers={"X-CSRF": "outro"})
        assert r.status_code == 400, rota
    assert v.estado() is None
    assert app.museu.ranking() == []


def test_area_administrativa_continua_fechada(app):
    v = Visitante(app)
    v.iniciar()
    assert v.c.get("/admin/").status_code == 302
    assert v.c.post("/admin/rodada/previa", data={"csrf": v.csrf}).status_code == 401


@pytest.mark.parametrize("apelido", ["", "   ", "A" * 17, "<script>", "AN\u200bA", "\U0001F600", "a\x00b", None, 5])
def test_apelido_invalido(app, apelido):
    v = Visitante(app)
    r = v.post("iniciar", {"apelido": apelido})
    assert r.status_code == 400 and r.json["codigo"] == "apelido"


def test_apelido_normalizado():
    assert normalizar_apelido("  joão   da silva ") == "JOÃO DA SILVA"
    assert normalizar_apelido("O'neil_2.0-x") == "O'NEIL_2.0-X"
    assert len(normalizar_apelido("x" * 16)) == 16


def test_pedidos_malformados(app):
    v = Visitante(app)
    e = v.iniciar()
    for corpo in ({}, {"fase": "0", "passo": 0, "uci": "e2e4"}, {"fase": 0, "passo": True, "uci": "x"},
                  {"fase": 0, "passo": 0, "uci": "z9z9"}, {"fase": 0, "passo": 0, "uci": None}):
        assert v.post("lance", corpo).status_code == 400, corpo
    assert v.c.post(API + "lance", data="lixo", headers={"X-CSRF": v.csrf}).status_code == 400
    assert v.estado()["sessao"]["erros"] == 0
    assert v.post("lance", {"fase": 3, "passo": 0, "uci": certo(app.museu, e)}).status_code == 409


def test_limite_de_partidas_por_aparelho(tmp_path):
    a = criar_app(tmp_path, TESTING=True)
    a.museu = Museu(tmp_path / "museu.db", pontuacao=replace(PONTUACAO, partidas_por_ip=3))
    v = Visitante(a)
    assert [v.post("iniciar", {"apelido": "A"}).status_code for _ in range(4)] == [200] * 3 + [429]


def test_lances_em_rajada_sao_freados(app, relogio):
    app.museu.p = replace(app.museu.p, intervalo_lance_ms=250)
    v = Visitante(app)
    e = v.iniciar()
    relogio.andar(1)
    assert v.lance(e, errado(app.museu, e)).status_code == 200
    r = v.lance(v.estado(), errado(app.museu, e))
    assert r.status_code == 429
    relogio.andar(.3)
    assert v.lance(v.estado(), errado(app.museu, e)).status_code == 200
    assert v.estado()["sessao"]["erros"] == 2


def test_sem_vazamento_das_solucoes(app):
    v = Visitante(app)
    proibidos = set()
    for d in app.museu.desafios:
        proibidos |= {d.explicacao, d.ressalva, *d.linha_principal()}
    # páginas e estáticos
    for url in ("/museu/", "/static/museu.js", "/static/museu.css", "/"):
        texto = v.c.get(url).get_data(as_text=True)
        assert not [p for p in proibidos if len(p) > 3 and p in texto], url
    for url in ("/museu/desafios.json", "/static/desafios.json", "/museu/api/desafios",
                "/static/../museu/desafios.json"):
        assert v.c.get(url).status_code == 404, url
    # APIs antes do acerto: nem a solução, nem a explicação
    e = v.iniciar()
    while e["sessao"]["situacao"] != "concluida":
        d = app.museu.por_id[e["desafio"]["id"]]
        antes = json.dumps([e, v.estado(), v.lance(e, errado(app.museu, e)).json])
        for chave in ("solucao", "explicacao", "revelado", "ressalva", "variantes"):
            assert f'"{chave}"' not in antes
        assert d.explicacao not in antes and d.linha_principal()[0] not in antes
        resolver_fase(v, v.estado())
        depois = v.estado()
        assert depois["desafio"]["revelado"]["explicacao"] == d.explicacao   # agora pode
        e = v.proximo(depois).json["estado"]


# --- partida ------------------------------------------------------------------------------

def test_inicio_de_sessao(app, relogio):
    v = Visitante(app)
    e = v.iniciar("player one")
    s, d = e["sessao"], e["desafio"]
    assert s == {"apelido": "PLAYER ONE", "pontos": 0, "resolvidos": 0, "erros": 0,
                 "historico": "", "fase": 0, "total": 6, "situacao": "jogando",
                 "relogio": True, "tempo_ms": 0}
    assert d["id"] == "einstein_oppenheimer" and d["lado"] == "brancas"
    assert d["fen"] == app.museu.desafios[0].fen and d["lances"] == [] and d["ultimo"] is None
    assert len(d["legais"]) == chess.Board(d["fen"]).legal_moves.count()
    relogio.andar(7.5)
    assert v.estado()["sessao"]["tempo_ms"] == 7500        # a partida continua após recarregar


def test_lance_ilegal_nao_conta(app):
    v = Visitante(app)
    e = v.iniciar()
    r = v.lance(e, "e1e8")
    assert r.status_code == 400 and r.json["codigo"] == "ilegal"
    assert v.estado()["sessao"]["erros"] == 0


def test_lance_errado_penaliza_e_permite_nova_tentativa(app):
    v = Visitante(app)
    e = v.iniciar()
    r = v.lance(e, errado(app.museu, e)).json
    assert r["resultado"] == "errado" and r["desconto"] == PONTUACAO.erro
    e = r["estado"]
    assert e["sessao"]["erros"] == 1 and e["sessao"]["historico"] == "E"
    assert e["desafio"]["lances"] == [] and e["desafio"]["fen"] == app.museu.desafios[0].fen
    assert v.lance(e, certo(app.museu, e)).json["resultado"] == "correto"


def test_sequencia_com_resposta_do_adversario(app):
    v = Visitante(app)
    e = v.iniciar()
    r = v.lance(e, "e5g6").json                          # 13.Nxg6
    assert r["resultado"] == "correto" and r["resposta"] == {"uci": "h7g6", "san": "hxg6"}
    e = r["estado"]
    assert e["desafio"]["lances"] == ["Nxg6", "hxg6"] and e["desafio"]["achados"] == 1
    assert e["desafio"]["ultimo"] == "h7g6" and "revelado" not in e["desafio"]
    r = v.lance(e, "h5h8").json                          # 14.Qxh8
    assert r["resultado"] == "resolvido"
    rev = r["estado"]["desafio"]["revelado"]
    assert rev["variantes"] == ["13. Nxg6 hxg6 14. Qxh8"]
    assert [p["san"] for p in rev["demonstracao"]] == [None, "Nxg6", "hxg6", "Qxh8"]
    assert r["estado"]["desafio"]["legais"] == []        # tabuleiro travado até NEXT


def test_todas_as_solucoes_sao_reconhecidas(app):
    v = Visitante(app)
    e = jogar_tudo(v, "CAMPEAO")
    f = e["final"]
    assert f["resolvidos"] == f["total"] == 6 and f["erros"] == 0
    assert f["posicao"] == 1 and f["recorde"] and f["top"]
    assert e["sessao"]["historico"] == "AAAAAA"
    with sqlite3.connect(app.museu.caminho) as c:
        assert c.execute("SELECT COUNT(*) FROM etapa WHERE situacao = 'resolvido'").fetchone()[0] == 6


def test_mate_em_dois_aceita_o_lance_chave(app):
    v = Visitante(app)
    e = v.iniciar()
    while e["desafio"]["id"] != "machado_problema_1877":
        resolver_fase(v, e)
        e = v.proximo(v.estado()).json["estado"]
    r = v.lance(e, "e8b5").json                          # 1.Bb5!
    assert r["resultado"] == "resolvido"
    rev = r["estado"]["desafio"]["revelado"]
    assert rev["mate"] and len(rev["variantes"]) == 6


# --- pontuação e tempo ------------------------------------------------------------------------

def test_formula_de_pontuacao():
    p = PONTUACAO
    d1, d3 = (replace(D.carregar()[0][2], dificuldade=k) for k in (1, 3))
    assert p.pontos(d1, 0, 0) == (1500, 500)
    assert p.pontos(d1, 60_000, 0) == (1250, 250)
    assert p.pontos(d1, 600_000, 2) == (800, 0)
    assert p.pontos(d3, 0, 0) == (round(1500 * p.multiplicador[2]), 500)
    assert p.pontos(d1, 600_000, 50) == (0, 0)           # nunca negativo
    assert p.pontos(replace(d1, pontos_base=2000), 600_000, 0) == (2000, 0)


def test_pontos_e_tempo_medidos_no_servidor(app, relogio):
    v = Visitante(app)
    e = v.iniciar()
    d0 = app.museu.desafios[0]
    r = resolver_fase(v, e, erros=2, relogio=relogio, segundos=30)
    esperado, bonus = PONTUACAO.pontos(d0, 30_000, 2)
    assert (r["pontos_fase"], r["bonus"]) == (esperado, bonus) == (1519, 375)   # (1000+375)×1,25 − 200
    s = r["estado"]["sessao"]
    assert s["pontos"] == esperado and s["tempo_ms"] == 30_000 and not s["relogio"]
    relogio.andar(100)                    # lendo a explicação: o cronômetro fica parado
    assert v.estado()["sessao"]["tempo_ms"] == 30_000
    # campos extras do cliente são ignorados
    e = v.post("proximo", {"fase": 0, "pontos": 999999, "tempo_ms": 1}).json["estado"]
    assert e["sessao"]["pontos"] == esperado
    relogio.andar(10)
    assert v.estado()["sessao"]["tempo_ms"] == 40_000


def test_pular_so_depois_de_erros(app, relogio):
    v = Visitante(app)
    e = v.iniciar()
    assert v.proximo(e).json["codigo"] == "pular"
    for _ in range(PONTUACAO.erros_para_pular):
        e = v.lance(e, errado(app.museu, e)).json["estado"]
    assert e["desafio"]["pode_pular"]
    relogio.andar(20)
    e = v.proximo(e).json["estado"]
    assert e["sessao"]["fase"] == 1 and e["sessao"]["historico"] == "EEEP"
    assert e["sessao"]["pontos"] == 0 and e["sessao"]["tempo_ms"] == 20_000
    assert "revelado" not in e["desafio"]                # pular não mostra a solução


def test_ranking_ordem_dos_criterios(app, relogio):
    # pontos › menor tempo › mais resolvidos
    jogos = [("LENTO", 40, 0), ("RAPIDO", 5, 0), ("ERROU", 5, 1)]
    for apelido, segundos, erros in jogos:
        v = Visitante(app)
        e = v.iniciar(apelido)
        for k in range(6):
            r = resolver_fase(v, e, erros=erros if k == 0 else 0, relogio=relogio, segundos=segundos)
            e = v.proximo(r["estado"]).json["estado"]
    rk = app.museu.ranking()
    assert [x["apelido"] for x in rk] == ["RAPIDO", "ERROU", "LENTO"]
    assert rk[0]["pontos"] > rk[1]["pontos"] > rk[2]["pontos"]
    assert e["final"]["posicao"] == 2 and not e["final"]["recorde"]


def test_desempate_por_tempo_e_resolvidos(tmp_path):
    m = Museu(tmp_path / "m.db")
    with m.transacao() as c:
        for i, (pts, tempo, res) in enumerate([(100, 50, 1), (100, 40, 1), (100, 40, 2), (200, 90, 1)]):
            c.execute("INSERT INTO sessao (id, apelido, desafios, criada_ms, fase_inicio_ms, "
                      "ultimo_ms, situacao, pontos, tempo_ms, resolvidos, concluida_ms) "
                      "VALUES (?, ?, '[]', 0, 0, 0, 'concluida', ?, ?, ?, ?)",
                      (f"s{i}", f"J{i}", pts, tempo, res, i))
    assert [x["apelido"] for x in m.ranking()] == ["J3", "J2", "J1", "J0"]
    with m.ler() as c:
        for i, pos in enumerate([4, 3, 2, 1]):
            assert m._posicao(c, c.execute("SELECT * FROM sessao WHERE id = ?", (f"s{i}",)).fetchone()) == pos


# --- encerramento, persistência e concorrência ------------------------------------------------

def test_finalizacao_acontece_uma_vez(app):
    v = Visitante(app)
    e = v.iniciar()
    for _ in range(5):
        resolver_fase(v, e)
        e = v.proximo(v.estado()).json["estado"]
    resolver_fase(v, e)
    e = v.estado()
    respostas = []
    fios = [threading.Thread(target=lambda: respostas.append(v.proximo(e))) for _ in range(6)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert sorted(r.status_code for r in respostas) == [200] + [409] * 5
    assert len(app.museu.ranking()) == 1
    assert v.post("lance", {"fase": 5, "passo": 1, "uci": "a1a2"}).status_code == 409
    assert v.estado()["final"]["posicao"] == 1


def test_ranking_persiste_apos_reiniciar(tmp_path):
    a = criar_app(tmp_path, TESTING=True)
    a.museu.p = replace(a.museu.p, intervalo_lance_ms=0)
    jogar_tudo(Visitante(a), "PERSISTE")
    b = criar_app(tmp_path, TESTING=True)                 # "reinicia o computador"
    rk = b.museu.ranking()
    assert [x["apelido"] for x in rk] == ["PERSISTE"]
    assert "PERSISTE" in b.test_client().get("/museu/api/ranking").get_data(as_text=True)


def test_visitantes_simultaneos(app):
    erros, n = [], 8

    def partida(k):
        try:
            jogar_tudo(Visitante(app), f"JOGADOR {k}")
        except BaseException as exc:      # noqa: BLE001 - repassa ao teste principal
            erros.append(exc)

    fios = [threading.Thread(target=partida, args=(k,)) for k in range(n)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert not erros, erros
    rk = app.museu.ranking(50)
    assert sorted(x["apelido"] for x in rk) == sorted(f"JOGADOR {k}" for k in range(n))
    assert all(x["resolvidos"] == 6 and x["erros"] == 0 for x in rk)


def test_cada_aparelho_tem_sua_partida(app):
    a, b = Visitante(app), Visitante(app)
    ea, eb = a.iniciar("ANA"), b.iniciar("BIA")
    a.lance(ea, errado(app.museu, ea))
    assert a.estado()["sessao"]["erros"] == 1 and b.estado()["sessao"]["erros"] == 0
    # o lance de um não vale na sessão do outro
    assert b.estado()["sessao"]["apelido"] == "BIA"


def test_partida_abandonada_expira(app, relogio):
    v = Visitante(app)
    e = v.iniciar()
    relogio.andar(PONTUACAO.expira_min * 60 + 1)
    assert v.estado() is None
    assert v.lance(e, certo(app.museu, e)).status_code == 410


def test_sair_esquece_a_partida_so_neste_aparelho(app):
    v = Visitante(app)
    v.iniciar()
    assert v.post("sair").status_code == 200
    assert v.estado() is None
    assert app.museu.ranking() == []


# --- isolamento ------------------------------------------------------------------------------

def test_dados_do_museu_isolados_do_torneio(app, tmp_path):
    g = Gerenciador(app.registro.atual())
    antes = g.foto()
    jogar_tudo(Visitante(app))
    assert Gerenciador(app.registro.atual()).foto() == antes
    assert app.museu.caminho == tmp_path / "museu.db" and app.museu.caminho.is_file()
    for banco in (tmp_path / "torneios").glob("*.db"):
        with sqlite3.connect(banco) as c:
            tabelas = {x[0] for x in c.execute("SELECT name FROM sqlite_master")}
        assert not {"sessao", "etapa"} & tabelas


def test_museu_nao_importa_o_torneio():
    import subprocess
    import sys
    codigo = "import sys, xadrez.museu.servico; print(*sys.modules)"
    m = set(subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, capture_output=True,
                           text=True, check=True).stdout.split())
    assert not {x for x in m if x.startswith("xadrez.")} - {
        "xadrez", "xadrez.museu", "xadrez.museu.servico", "xadrez.museu.desafios"}


def test_sem_python_chess_o_site_continua(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "chess", None)
    a = criar_app(tmp_path, TESTING=True)
    assert not a.museu.disponivel
    c = a.test_client()
    assert "indisponível" in c.get("/museu/").get_data(as_text=True)
    assert c.get("/").status_code == 200
    v = Visitante(a)
    assert v.post("iniciar", {"apelido": "X"}).status_code == 503


# --- interface ----------------------------------------------------------------------------------

def test_recursos_locais_e_tela_de_celular(app):
    c = app.test_client()
    html = c.get("/museu/").get_data(as_text=True)
    assert 'name="viewport"' in html and "width=device-width" in html
    for recurso in re.findall(r'(?:src|href)="([^"]+)"', html):
        assert recurso.startswith("/"), recurso                     # nada de fora
        assert c.get(recurso).status_code == 200, recurso
    css = c.get("/static/museu.css").get_data(as_text=True)
    assert "@media (max-width: 560px)" in css and "prefers-reduced-motion" in css
    # CSS isolado: toda regra de nível superior começa por .museu (nada de seletor global)
    soltas = [x for x in css.splitlines() if x and not x[0].isspace()
              and not x.startswith(("/*", "@", "}", ".museu", "body.museu"))
              and not re.match(r"\s*(?:\d+%|to|from)\b", x)]
    assert not soltas, soltas
    js = c.get("/static/museu.js").get_data(as_text=True)
    assert "innerHTML" not in js                                      # textos sempre escapados
    for id_ in re.findall(r'\$\("([\w-]+)"\)', js):
        assert f'id="{id_}"' in html, id_


def test_telao_tem_acesso_discreto_ao_museu(app):
    for url in ("/", "/demo/"):
        html = app.test_client().get(url).get_data(as_text=True)
        assert 'href="/museu/"' in html and "Museu interativo" in html


def test_apelido_escapado_no_ranking(app):
    v = Visitante(app)
    jogar_tudo(v, "d'ávila")
    assert app.test_client().get("/museu/api/ranking").json["ranking"][0]["apelido"] == "D'ÁVILA"
