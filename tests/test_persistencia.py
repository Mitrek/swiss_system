"""SQLite, serviços, concorrência e recuperação."""
import json
import os
import random
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from xadrez import conferencia, servicos, validador
from xadrez.dominio import DESISTENTE, INATIVO, par
from xadrez.motor import cliente, modelos as M, planejador
from xadrez.persistencia.banco import Banco, ErroBanco, verificar_arquivo
from xadrez.persistencia.registro import Registro
from xadrez.servicos import Demonstracao, ErroRegra, Gerenciador

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def rapido(monkeypatch):
    """Motor no próprio processo (o subprocesso é exercitado em testes próprios)."""
    monkeypatch.setattr(cliente, "gerar", lambda e, **k: planejador.gerar(e))
    monkeypatch.setattr(cliente, "planejar", lambda e, **k: planejador.planejar(e))
    monkeypatch.setattr(cliente, "verificar_manual",
                        lambda e, r, **k: planejador.verificar_manual(e, r))
    monkeypatch.setattr(cliente, "alternativas",
                        lambda e, wo=(), **k: planejador.alternativas(e, wo))


@pytest.fixture
def g(tmp_path, rapido):
    return novo(tmp_path / "t.db")


def novo(caminho, n=12, semente=7):
    g = Gerenciador(Banco(caminho).criar(semente=semente))
    for i in range(1, n + 1):
        g.adicionar_jogador(f"Jogador {i:02d}", 2000 - i * 10)
    return g


def publicar(g):
    r = g.gerar_previa()
    assert r.ok, r
    f = g.foto()
    assert g.confirmar_rodada(f.versao, f.torneio.numero_proxima)


def resultados(g, rng=None, quantos=None):
    rng = rng or random.Random(1)
    for p in g.foto().torneio.rodada_atual.partidas[:quantos]:
        if not p.resultado:
            g.lancar_resultado(p.id, rng.choice(["1-0", "1/2", "0-1"]), p.revisao)


def auditar(g):
    t = g.foto().torneio
    assert validador.auditar_torneio(t) == []
    assert conferencia.conferir(t, servicos.calcular(t)) == []
    return t


# --- ciclo completo --------------------------------------------------------------------

@pytest.mark.parametrize("n", [11, 12, 13])
def test_torneio_completo(tmp_path, rapido, n):
    g, rng = novo(tmp_path / "t.db", n), random.Random(n)
    for k in range(1, 8):
        publicar(g)
        t = auditar(g)
        assert len(t.plano) == 7 - k
        assert g.situacao_plano(g.foto())["nivel"] == "ok"
        resultados(g, rng)
        auditar(g)
    assert g.foto().torneio.encerrado
    with pytest.raises(ErroRegra, match="Todas as rodadas"):
        g.gerar_previa()
    assert len(g.banco.listar_backups()) == 14


def test_muitos_torneios_no_banco(tmp_path, rapido):
    """Simulações passando pelo SQLite, com desistências e retornos."""
    for s in range(int(os.environ.get("XADREZ_TORNEIOS_BANCO", 12))):
        rng = random.Random(s)
        g = novo(tmp_path / f"{s}.db", rng.choice((11, 12, 13)), s)
        while not g.foto().torneio.encerrado:
            publicar(g)
            auditar(g)
            if rng.random() < 0.3:
                t = g.foto().torneio
                if len(t.ativos) > 9:
                    g.mudar_situacao(rng.choice(t.ativos).id, rng.choice((INATIVO, DESISTENTE)))
            resultados(g, rng)
            f = g.foto()
            if not f.torneio.encerrado:
                assert g.situacao_plano(f)["nivel"] == "ok", (s, g.situacao_plano(f))


def test_configuracao_inicial_do_bbm(tmp_path):
    cfg = Gerenciador(Registro(tmp_path).atual()).foto().config
    assert (cfg["nome"], cfg["data"], cfg["horario"], cfg["encerramento"], cfg["ritmo"],
            cfg["total_rodadas"], cfg["politica_folga"]) == (
        "1º Torneio de Xadrez do 10º BBM", "2026-12-18", "09:00", "11:20", "5+5", 7, "max_um")


# --- proteção contra inconsistências ----------------------------------------------------

def test_proxima_rodada_exige_resultados(g):
    publicar(g)
    resultados(g, quantos=5)
    with pytest.raises(ErroRegra, match="pendente"):
        g.gerar_previa()


def test_clique_duplo_na_confirmacao(g):
    g.gerar_previa()
    v = g.foto().versao
    assert g.confirmar_rodada(v, 1) is True
    assert g.confirmar_rodada(v, 1) is False
    assert len(g.foto().torneio.rodadas) == 1


def test_confirmacoes_simultaneas(g):
    g.gerar_previa()
    v = g.foto().versao
    feitos, barreira = [], threading.Barrier(8)

    def clicar():
        barreira.wait()
        feitos.append(Gerenciador(Banco(g.banco.caminho)).confirmar_rodada(v, 1))
    ts = [threading.Thread(target=clicar) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(feitos) == [False] * 7 + [True]
    assert len(auditar(g).rodadas) == 1


def test_previas_simultaneas_calculam_uma_vez(g, monkeypatch):
    chamadas = []
    monkeypatch.setattr(cliente, "gerar",
                        lambda e, **k: (chamadas.append(1), planejador.gerar(e))[1])
    ts = [threading.Thread(target=g.gerar_previa) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(chamadas) == 1


def test_previa_obsoleta_e_recusada(g):
    g.gerar_previa()
    v = g.foto().versao
    g.editar_jogador(1, "Outro nome", 100)
    assert g.foto().previa is None
    with pytest.raises(ErroRegra, match="desatualizada"):
        g.confirmar_rodada(v, 1)


def test_previa_adulterada_e_barrada_pelo_validador(g):
    publicar(g)
    resultados(g)
    g.gerar_previa()
    f = g.foto()
    ruim = f.previa["resultado"]
    ruim["rodada"]["mesas"] = [[p.brancas, p.pretas] for p in f.torneio.rodada_atual.partidas]
    with g.banco.transacao() as c:
        c.execute("UPDATE previa SET dados = ?", (json.dumps({"resultado": ruim}),))
    with pytest.raises(ErroRegra, match="validador"):
        g.confirmar_rodada(f.versao, 2)
    assert len(g.foto().torneio.rodadas) == 1


def test_dois_aparelhos_no_mesmo_resultado(g):
    publicar(g)
    p = g.foto().torneio.rodada_atual.partidas[0]
    g.lancar_resultado(p.id, "1-0", p.revisao)
    assert g.lancar_resultado(p.id, "1-0", p.revisao)["concluiu"] is False   # mesmo clique
    with pytest.raises(ErroRegra, match="Outro aparelho"):
        g.lancar_resultado(p.id, "0-1", p.revisao)


def test_banco_recusa_dados_inconsistentes(g):
    publicar(g)
    p = g.foto().torneio.rodada_atual.partidas[0]
    for sql in (f"INSERT INTO rodada VALUES (1, NULL, NULL, NULL, '', '', '')",
                f"INSERT INTO partida (rodada, mesa, brancas, pretas) VALUES (1, 9, {p.brancas}, 2)",
                f"UPDATE partida SET resultado = 'xx'", "DELETE FROM jogador WHERE id = 1"):
        with pytest.raises(sqlite3.IntegrityError):
            with g.banco.transacao() as c:
                c.execute(sql)


# --- correções -------------------------------------------------------------------------

def test_correcao_exige_decisao_e_mantem_confrontos(g):
    publicar(g)
    resultados(g)
    p = g.foto().torneio.rodadas[0].partidas[0]
    publicar(g)
    antes = [(x.brancas, x.pretas) for x in g.foto().torneio.rodadas[1].partidas]
    outro = "0-1" if p.resultado != "0-1" else "1-0"
    with pytest.raises(ErroRegra) as e:
        g.lancar_resultado(p.id, outro, p.revisao)
    assert e.value.codigo == "decisao" and e.value.extra["pode_cancelar"]
    g.lancar_resultado(p.id, outro, p.revisao, "manter")
    t = auditar(g)
    assert t.rodadas[0].partidas[0].resultado == outro
    assert [(x.brancas, x.pretas) for x in t.rodadas[1].partidas] == antes


def test_correcao_cancelando_a_rodada_publicada(g):
    publicar(g)
    resultados(g)
    p = g.foto().torneio.rodadas[0].partidas[0]
    publicar(g)
    g.lancar_resultado(p.id, "WO-D", p.revisao, "cancelar")
    f = g.foto()
    assert len(f.torneio.rodadas) == 1 and len(f.torneio.plano) == 6
    assert g.situacao_plano(f)["nivel"] == "ok"
    publicar(g)


def test_correcao_nao_cancela_rodada_com_resultado(g):
    publicar(g)
    resultados(g)
    p = g.foto().torneio.rodadas[0].partidas[0]
    publicar(g)
    resultados(g, quantos=1)
    with pytest.raises(ErroRegra, match="não pode mais"):
        g.lancar_resultado(p.id, "WO-D", p.revisao, "cancelar")
    with pytest.raises(ErroRegra, match="pendente"):
        g.lancar_resultado(p.id, None, p.revisao, "manter")


def test_desfazer_resultado_da_rodada_atual(g):
    publicar(g)
    p = g.foto().torneio.rodada_atual.partidas[0]
    r = g.lancar_resultado(p.id, "1-0", p.revisao)
    g.lancar_resultado(p.id, None, r["revisao"])
    assert g.foto().torneio.rodada_atual.pendentes == 6


# --- elenco -----------------------------------------------------------------------------

def test_desistencia_no_meio_da_rodada(g):
    publicar(g)
    p = g.foto().torneio.rodada_atual.partidas[0]
    aviso = g.mudar_situacao(p.brancas, DESISTENTE)
    t = g.foto().torneio
    assert "W.O." in aviso and t.rodada_atual.partidas[0].resultado == "WO-P"
    assert all(r["folga"] is not None for r in t.plano)       # agora são 11
    resultados(g)
    publicar(g)
    t = auditar(g)
    assert t.rodada_atual.folga == t.rodada_atual.arbitro


def test_dois_desistentes_na_mesma_mesa(g):
    publicar(g)
    p = g.foto().torneio.rodada_atual.partidas[0]
    g.mudar_situacao(p.brancas, DESISTENTE, registrar_wo=False)
    g.mudar_situacao(p.pretas, DESISTENTE)
    assert g.foto().torneio.rodada_atual.partidas[0].resultado == "WO-D"


def test_jogador_atrasado(g):
    publicar(g)
    resultados(g)
    novo_id = g.adicionar_jogador("Atrasado", 3000)
    publicar(g)
    t = auditar(g)
    assert novo_id in t.rodada_atual.participantes()


def test_nao_exclui_quem_ja_jogou(g):
    publicar(g)
    with pytest.raises(ErroRegra, match="desistência"):
        g.remover_jogador(1)


def test_validacoes_de_cadastro(g):
    for nome, rating in (("", 0), ("X", "abc"), ("X", -1), ("X", 9999), ("JOGADOR 01", 0)):
        with pytest.raises(ErroRegra):
            g.adicionar_jogador(nome, rating)
    g.adicionar_jogador("Álvaro")
    with pytest.raises(ErroRegra):
        g.adicionar_jogador("álvaro")


@pytest.mark.parametrize("texto,cod", [
    ("Nome;Rating\nÉrica;1500\nBeto;1400\n", "utf-8-sig"),
    ("Érica,1500\r\nBeto,1400\r\n", "utf-8"),
    ("nome;rating\nÉrica;1500\nBeto;1400", "cp1252"),
    ("Érica\t1500\n\nBeto\t1400", "utf-8"),
])
def test_csv(tmp_path, texto, cod):
    g = Gerenciador(Banco(tmp_path / "x.db").criar())
    r = g.importar_csv(texto.encode(cod))
    assert r["novos"] == ["Érica", "Beto"]
    assert [j.rating for j in g.foto().torneio.jogadores.values()] == [1500, 1400]
    assert len(g.importar_csv(texto.encode(cod))["ignorados"]) == 2


# --- situações excepcionais ---------------------------------------------------------------

def test_ajuste_manual_repetido_exige_autorizacao(g):
    publicar(g)
    resultados(g)
    ps = g.foto().torneio.rodada_atual.partidas
    x, y, resto = ps[0], ps[1], ps[2:]
    # repete a mesa 1 e redistribui as outras
    livres = [i for p in [y] + resto for i in (p.brancas, p.pretas)]
    mesas = [[x.brancas, x.pretas]] + [[livres[k], livres[k + 3]] for k in (0, 1, 2)]
    sobra = [i for i in livres if not any(i in m for m in mesas)]
    mesas += [[sobra[0], sobra[2]], [sobra[1], sobra[3]]]
    with pytest.raises(ErroRegra) as e:
        g.previa_manual(mesas, None)
    assert e.value.codigo == "repeticao"
    with pytest.raises(ErroRegra, match="justificativa"):
        g.previa_manual(mesas, None, autorizar_repeticao=True)
    r = g.previa_manual(mesas, None, "pedido da organização", autorizar_repeticao=True)
    assert any("repetido" in m for m in r.mensagens)
    g.confirmar_rodada(g.foto().versao, 2)
    t = auditar(g)
    assert par(x.brancas, x.pretas) in t.pares_proibidos()      # não vira licença permanente
    with g.banco.ler() as c:
        d = [json.loads(a["detalhes"]) for a in c.execute(
            "SELECT * FROM auditoria WHERE acao = 'rodada_confirmada'")]
    assert d[-1]["justificativa"] == "pedido da organização"


def test_inviavel_informa_e_reduz_rodadas(tmp_path, rapido):
    g = novo(tmp_path / "t.db", 6)                 # 6 jogadores: no máximo 5 rodadas
    r = g.gerar_previa()
    assert r.situacao == M.INVIAVEL and not r.ok
    alt = g.alternativas()
    assert alt["novo_total"] == 5
    with pytest.raises(ErroRegra, match="justificativa"):
        g.flexibilizar("reduzir_rodadas", "", 5)
    g.flexibilizar("reduzir_rodadas", "poucos jogadores", alt["novo_total"])
    publicar(g)


def test_inviavel_autoriza_repeticoes(tmp_path, rapido):
    g = novo(tmp_path / "t.db", 4)
    g.configurar(total_rodadas=4)
    g.configurar(total_rodadas=3)
    for _ in range(3):
        publicar(g)
        resultados(g)
    g.configurar(total_rodadas=4)                  # todos já se enfrentaram
    assert g.gerar_previa().situacao == M.INVIAVEL
    assert g.situacao_plano(g.foto())["nivel"] == "erro"
    alt = g.alternativas()
    assert len(alt["repeticoes"]) == 2
    g.flexibilizar("repeticoes", "rodada extra combinada", pares=[x["par"] for x in alt["repeticoes"]])
    publicar(g)
    assert auditar(g).rodada_atual.numero == 4


def test_desistencia_que_inviabiliza_e_avisada(tmp_path, rapido):
    g = novo(tmp_path / "t.db", 8)                 # 8 jogadores, 7 rodadas: turno completo
    publicar(g)
    resultados(g)
    for i in (1, 2):
        aviso = g.mudar_situacao(i, DESISTENTE)
    assert "não há plano garantido" in aviso


# --- continuidade ---------------------------------------------------------------------------

def test_reabre_apos_encerramento(g):
    publicar(g)
    resultados(g, quantos=3)
    antes = g.foto()
    depois = Gerenciador(Banco(g.banco.caminho)).foto()
    assert depois.torneio == antes.torneio and len(depois.torneio.plano) == 6


def test_processo_morto_no_meio_da_transacao(g):
    """Mata o processo com uma confirmação pela metade: nada pode ficar gravado."""
    publicar(g)
    antes = g.foto().torneio
    codigo = f"""
import os, sys
sys.path.insert(0, {str(RAIZ)!r})
from xadrez.persistencia.banco import Banco
b = Banco({str(g.banco.caminho)!r})
c = b.conectar(); c.execute("BEGIN IMMEDIATE")
c.execute("DELETE FROM plano"); c.execute("UPDATE partida SET resultado = '1-0'")
c.execute("INSERT INTO rodada VALUES (2, NULL, NULL, NULL, '', '', '')")
os._exit(9)
"""
    assert subprocess.run([sys.executable, "-c", codigo]).returncode == 9
    assert g.foto().torneio == antes
    resultados(g)
    publicar(g)
    auditar(g)


def test_recupera_plano_perdido(g):
    publicar(g)
    with g.banco.transacao() as c:
        c.execute("DELETE FROM plano")
    assert g.situacao_plano(g.foto())["nivel"] == "alerta"
    g.recuperar()
    assert g.situacao_plano(g.foto())["nivel"] == "ok"


def test_otimizador_fora_do_ar_durante_o_torneio(g, monkeypatch):
    publicar(g)

    def fora(*a, **k):
        raise cliente.FalhaWorker(M.ERRO, "fora do ar")
    monkeypatch.setattr(cliente, "_chamar", fora)
    monkeypatch.setattr(cliente, "gerar", CLIENTE_GERAR)
    for k in range(2, 8):
        resultados(g)
        publicar(g)
        assert g.foto().torneio.rodada_atual.origem == M.ORIGEM_PLANO
    resultados(g)
    assert auditar(g).encerrado


CLIENTE_GERAR = cliente.gerar      # referência original, antes dos monkeypatches


# --- backup -----------------------------------------------------------------------------------

def test_backup_e_restauracao(g):
    publicar(g)
    resultados(g)
    b = g.banco.backup("teste")
    esperado = g.foto().torneio
    publicar(g)
    v = g.foto().versao
    g.restaurar(b)
    f = g.foto()
    assert f.torneio == esperado and f.versao > v
    assert any("antes-de-restaurar" in p.name for p in g.banco.listar_backups())
    publicar(g)
    auditar(g)


def test_backup_invalido_e_recusado_sem_dano(g, tmp_path):
    publicar(g)
    antes = g.foto()
    lixo = tmp_path / "lixo.db"
    lixo.write_bytes(b"isto nao e um banco" * 500)
    outro = tmp_path / "outro.db"
    c = sqlite3.connect(outro)
    c.execute("CREATE TABLE x (a)")
    c.commit()
    c.close()
    bom = g.banco.backup("x").read_bytes()
    trunc = tmp_path / "trunc.db"
    trunc.write_bytes(bom[:len(bom) // 2])
    for arq in (lixo, outro, trunc, tmp_path / "nao_existe.db"):
        with pytest.raises(ErroBanco):
            g.restaurar(arq)
    assert g.foto() == antes
    assert not (tmp_path / "nao_existe.db").exists()


def test_exportacoes(g):
    publicar(g)
    resultados(g)
    d = json.loads(json.dumps(g.exportar_json()))
    assert len(d["classificacao"]) == 12 and d["rodadas"][0]["partidas"][0]["resultado"]
    assert g.exportar_csv("classificacao").count("\n") == 13
    assert "Brancas" in g.exportar_csv("partidas")
    g.editar_jogador(1, "=1+1", 0)
    assert "'=1+1" in g.exportar_csv("jogadores")


# --- torneios e demonstração -------------------------------------------------------------------

def test_registro_de_torneios(tmp_path):
    r = Registro(tmp_path)
    a = r.atual()
    b = r.novo({"nome": "1º Torneio de Xadrez do 10º BBM"})
    assert a.caminho != b.caminho and r.atual().caminho == b.caminho
    r.abrir(a.caminho.name)
    assert Registro(tmp_path).atual().caminho == a.caminho
    (tmp_path / "atual.txt").unlink()
    r.atual()
    assert len(r.listar()) == 2                     # não cria outro por engano
    with pytest.raises(ErroBanco):
        r.abrir("../segredos.json")


def test_demo_separada_do_real(tmp_path, rapido):
    r = Registro(tmp_path)
    real = Gerenciador(r.atual())
    d = Demonstracao(r.demo())
    d.reiniciar()
    d.simular_tudo()
    t = d.foto().torneio
    assert t.encerrado and len(t.jogadores) == 12
    assert validador.auditar_torneio(t) == []
    assert real.foto().torneio.jogadores == {}
    d.reiniciar()
    assert d.foto().torneio.rodadas == []
