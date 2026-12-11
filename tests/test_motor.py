"""Motor de emparceiramento: regras, antecipação e contingência."""
import itertools
import random
from dataclasses import replace

import pytest
from ortools.sat.python import cp_model

from xadrez import validador
from xadrez.dominio import max_rodadas, par
from xadrez.motor import cliente, modelos as M, planejador, reserva, solver
from xadrez.motor.modelos import Estado, JogadorEstado


def estado_novo(n, rodadas=7, **kw):
    return Estado(1, rodadas, [JogadorEstado(i, 2000 - 10 * i) for i in range(1, n + 1)], **kw)


def conferir(estado, r):
    assert r.ok, r
    assert validador.validar_sequencia(
        [j.id for j in estado.jogadores], [r.rodada] + r.plano, estado.proibidos,
        {j.id: j.folgas for j in estado.jogadores},
        next((j.id for j in estado.jogadores if j.folga_anterior), None),
        estado.politica_folga) == []
    assert len(r.plano) == estado.restantes - 1


def avancar(estado, r, rng=None):
    """Aplica a rodada e resultados aleatórios."""
    rng = rng or random.Random(0)
    jog = {j.id: replace(j, folga_anterior=False) for j in estado.jogadores}
    for b, p in r.rodada["mesas"]:
        pb = rng.choice((0, 1, 2))
        jog[b] = replace(jog[b], pontos=jog[b].pontos + pb, cores=jog[b].cores + "B")
        jog[p] = replace(jog[p], pontos=jog[p].pontos + 2 - pb, cores=jog[p].cores + "P")
    f = r.rodada["folga"]
    if f is not None:
        jog[f] = replace(jog[f], pontos=jog[f].pontos + 2, folgas=jog[f].folgas + 1,
                         folga_anterior=True)
    return replace(estado, rodada=estado.rodada + 1, jogadores=list(jog.values()),
                   proibidos=estado.proibidos + [par(*m) for m in r.rodada["mesas"]],
                   plano=r.plano)


# --- funcionamento básico ----------------------------------------------------------

@pytest.mark.parametrize("n", range(2, 15))
def test_torneio_no_limite_de_rodadas(n):
    """Inclui o turno completo (todos contra todos), o caso mais apertado."""
    e = estado_novo(n, rodadas=min(max_rodadas(n), 11))
    while e.restantes:
        r = planejador.gerar(e)
        conferir(e, r)
        e = avancar(e, r, random.Random(n))


def test_primeira_rodada_metade_superior_contra_inferior():
    r = planejador.gerar(estado_novo(12))
    assert r.situacao == M.OTIMA
    assert {par(*m) for m in r.rodada["mesas"]} == {(i, i + 6) for i in range(1, 7)}


def test_primeira_rodada_impar_folga_o_maior_rating():
    r = planejador.gerar(estado_novo(11))
    assert r.rodada["folga"] == 1
    assert {par(*m) for m in r.rodada["mesas"]} == {(i, i + 5) for i in range(2, 7)}


def test_resultado_reproduzivel():
    a, b = planejador.gerar(estado_novo(12, semente=9)), planejador.gerar(estado_novo(12, semente=9))
    assert a.rodada == b.rodada


def test_estado_vai_e_volta_em_json():
    e = estado_novo(5, proibidos=[(1, 2)])
    assert Estado.from_dict(e.to_dict()) == e


def test_evita_terceira_cor_seguida_quando_ha_opcao():
    js = [JogadorEstado(1, pontos=4, cores="BB"), JogadorEstado(2, pontos=4, cores="BB"),
          JogadorEstado(3, pontos=3, cores="PP"), JogadorEstado(4, pontos=3, cores="PP")]
    r = planejador.gerar(Estado(3, 3, js))
    assert {tuple(m) for m in r.rodada["mesas"]} <= {(3, 1), (3, 2), (4, 1), (4, 2)}


def test_cor_nunca_impede_a_rodada():
    js = [JogadorEstado(i, cores="BBBBB") for i in (1, 2)]
    conferir(Estado(6, 6, js), planejador.gerar(Estado(6, 6, js)))


def test_diferenca_de_pontos_nunca_impede_a_rodada():
    js = [JogadorEstado(1, pontos=12), JogadorEstado(2, pontos=0)]
    conferir(Estado(7, 7, js), planejador.gerar(Estado(7, 7, js)))


# --- W.O. administrativo -------------------------------------------------------------

def jogar_impar(politica, n=11):
    e, folgas, avisos = estado_novo(n, politica_folga=politica), [], []
    while e.restantes:
        r = planejador.gerar(e)
        conferir(e, r)
        folgas.append(r.rodada["folga"])
        avisos.append(" ".join(r.mensagens))
        e = avancar(e, r)
    return folgas, avisos


def test_regra_literal_repete_o_mesmo_jogador_e_alerta():
    folgas, avisos = jogar_impar("literal")
    assert folgas == [1] * 7                      # a distorção prevista no regulamento
    assert all("ALERTA" in a for a in avisos[1:])


def test_maximo_um_nunca_repete():
    folgas, _ = jogar_impar("max_um")
    assert len(set(folgas)) == 7


def test_nao_consecutivo():
    folgas, _ = jogar_impar("nao_consecutivo")
    assert all(a != b for a, b in zip(folgas, folgas[1:]))


def test_ordem_do_wo_administrativo():
    js = [JogadorEstado(1, 1500, 4, "BP"), JogadorEstado(2, 1500, 2, "B"),
          JogadorEstado(3, 1400, 3, "B"), JogadorEstado(4, 1600, 2, "P"),
          JogadorEstado(5, 1700, 2, "P")]
    # menos partidas (2,3,4,5) > mais pontos (3) > maior rating (5, 4, 2)
    assert M.ordem_folga(Estado(3, 3, js)) == [3, 5, 4, 2, 1]


def test_wo_cede_a_viabilidade():
    """O 1º da fila não pode folgar se os demais não puderem jogar entre si."""
    js = [JogadorEstado(1, pontos=4), JogadorEstado(2, pontos=2), JogadorEstado(3)]
    r = planejador.gerar(Estado(1, 1, js, proibidos=[(2, 3)]))
    assert r.rodada["folga"] == 2
    assert any("inviabilizaria" in m for m in r.mensagens)


# --- becos sem saída ------------------------------------------------------------------

def armadilha_k5():
    """10 jogadores; 4 rodadas entre {1..5} e {6..10}. Uma 5ª rodada entre os grupos
    esgotaria os confrontos cruzados e deixaria dois grupos fechados de 5 (ímpares)."""
    cruzados = [(a, 6 + (a - 1 + k) % 5) for k in range(4) for a in range(1, 6)]
    e = Estado(5, 7, [JogadorEstado(i, 1500) for i in range(1, 11)], proibidos=cruzados)
    ruim = {"mesas": [[a, 6 + (a - 1 + 4) % 5] for a in range(1, 6)], "folga": None}
    return e, ruim


def test_armadilha_apos_quarta_rodada_e_recusada():
    e, ruim = armadilha_k5()
    # isoladamente a rodada é válida: um sistema sem antecipação a aceitaria
    assert validador.validar_rodada(range(1, 11), ruim["mesas"], None, e.proibidos) == []
    r = planejador.verificar_manual(e, ruim)
    assert not r.ok and r.situacao == M.INVIAVEL
    # e a busca exaustiva, sem OR-Tools, confirma a prova
    assert reserva.resolver(planejador._apos(e, ruim), 20)[0] == reserva.IMPOSSIVEL


def test_gerador_escapa_da_armadilha_mesmo_com_pontuacao_atraente():
    """Empates de pontos empurram para a rodada ruim; o modelo conjunto tem de recusá-la."""
    e, ruim = armadilha_k5()
    for k, (a, b) in enumerate(ruim["mesas"]):
        for j in e.jogadores:
            if j.id in (a, b):
                j.pontos = 2 * k
    isolada = solver.otimizar(e, 1, 5)
    assert {par(*m) for m in isolada.rodadas[0]["mesas"]} == {par(*m) for m in ruim["mesas"]}
    r = planejador.gerar(e)
    conferir(e, r)
    assert r.conjunto and r.situacao == M.OTIMA
    assert {par(*m) for m in r.rodada["mesas"]} != {par(*m) for m in ruim["mesas"]}


def test_inviabilidade_comprovada_e_alternativas():
    e, ruim = armadilha_k5()
    e2 = planejador._apos(e, ruim)
    r = planejador.gerar(e2)
    assert r.situacao == M.INVIAVEL and not r.ok
    alt = planejador.alternativas(e2)
    assert alt["rodadas_possiveis"] == 0 and len(alt["repeticoes"]) >= 1


def test_rodadas_demais():
    r = planejador.gerar(estado_novo(6, rodadas=6))
    assert r.situacao == M.INVIAVEL
    assert planejador.alternativas(estado_novo(6, rodadas=6))["novo_total"] == 5


@pytest.mark.parametrize("n", [0, 1])
def test_poucos_jogadores(n):
    assert planejador.gerar(estado_novo(n)).situacao == M.INVIAVEL


def test_doze_jogadores_prefixo_aleatorio_sempre_tem_continuacao():
    """Teorema em docs/ALGORITMO.md: com 12 jogadores e 7 rodadas não há beco."""
    for s in range(30):
        rng = random.Random(s)
        usados = []
        for r in range(6):
            e = Estado(r + 1, r + 1, [JogadorEstado(i) for i in range(1, 13)], proibidos=usados)
            import time
            rod = reserva._buscar(e, time.monotonic() + 5, rng)
            usados = usados + [par(*m) for m in rod[0]["mesas"]]
        e = Estado(7, 7, [JogadorEstado(i) for i in range(1, 13)], proibidos=usados)
        assert planejador.gerar(e).ok


def test_provas_de_inviabilidade_conferem_com_busca_exaustiva():
    vistos = set()
    for s in range(150):
        rng = random.Random(s)
        n = rng.choice((5, 6, 7, 8))
        pares = list(itertools.combinations(range(1, n + 1), 2))
        e = Estado(1, rng.randint(1, 3), [JogadorEstado(i) for i in range(1, n + 1)],
                   proibidos=rng.sample(pares, rng.randint(0, len(pares) - 1)),
                   politica_folga=rng.choice(("max_um", "nao_consecutivo", "literal")))
        st, _ = reserva.resolver(e, 20)
        assert st != reserva.LIMITE
        r = planejador.gerar(e)
        assert r.ok == (st == reserva.ENCONTRADA), (s, st, r)
        assert r.ok or r.situacao == M.INVIAVEL
        vistos.add(r.ok)
    assert vistos == {True, False}


def test_caminho_rapido_equivale_ao_modelo_conjunto():
    """Os valores ótimos de cada etapa devem ser idênticos."""
    for s in range(12):
        rng = random.Random(s)
        e = estado_novo(rng.choice((8, 9, 10, 11, 12)), semente=s)
        for _ in range(rng.randint(1, 5)):
            e = avancar(e, planejador.gerar(e), rng)
        r = planejador.gerar(e)
        conj = solver.otimizar(e, e.restantes, 60, trabalhadores=4)
        assert conj.status == solver.ENCONTRADA
        assert r.etapas == conj.etapas


# --- contingência e falhas ---------------------------------------------------------------

@pytest.fixture
def com_plano():
    e = estado_novo(12)
    return avancar(e, planejador.gerar(e))


def forcar_status(monkeypatch, status):
    monkeypatch.setattr(cp_model.CpSolver, "solve", lambda self, m, *a: status)


def test_timeout_usa_plano_e_nunca_vira_inviabilidade(monkeypatch, com_plano):
    forcar_status(monkeypatch, cp_model.UNKNOWN)
    r = planejador.gerar(com_plano)
    conferir(com_plano, r)
    assert (r.situacao, r.origem, r.causa) == (M.VALIDA, M.ORIGEM_PLANO, M.TEMPO_ESGOTADO)


def test_timeout_sem_plano_usa_reserva(monkeypatch, com_plano):
    forcar_status(monkeypatch, cp_model.UNKNOWN)
    e = replace(com_plano, plano=[])
    r = planejador.gerar(e)
    conferir(e, r)
    assert r.origem == M.ORIGEM_RESERVA


def test_timeout_total_nao_e_declarado_inviavel(monkeypatch, com_plano):
    forcar_status(monkeypatch, cp_model.UNKNOWN)
    monkeypatch.setattr(reserva, "resolver", lambda *a, **k: (reserva.LIMITE, []))
    r = planejador.gerar(replace(com_plano, plano=[]))
    assert r.situacao == M.TEMPO_ESGOTADO and not r.ok


def test_tempo_minimo_real(com_plano):
    r = planejador.gerar(com_plano, limite=0.0001)
    conferir(com_plano, r)
    assert r.situacao == M.VALIDA


def test_contradicao_com_plano_valido_e_erro_interno(monkeypatch, com_plano):
    forcar_status(monkeypatch, cp_model.INFEASIBLE)
    r = planejador.gerar(com_plano)
    conferir(com_plano, r)
    assert r.causa == M.ERRO


def test_excecao_no_otimizador(monkeypatch, com_plano):
    def quebrar(*a, **k):
        raise RuntimeError("falha simulada")
    monkeypatch.setattr(solver, "otimizar", quebrar)
    r = planejador.gerar(com_plano)
    conferir(com_plano, r)
    assert r.origem == M.ORIGEM_PLANO and r.causa == M.ERRO


def test_ortools_ausente(monkeypatch, com_plano):
    monkeypatch.setattr(planejador, "solver", None)
    conferir(com_plano, planejador.gerar(com_plano))


def test_solucao_invalida_do_otimizador_e_rejeitada(monkeypatch, com_plano):
    """O validador independente barra um otimizador defeituoso."""
    ruim = [{"numero": 2, "mesas": [list(p) for p in com_plano.proibidos], "folga": None}]
    monkeypatch.setattr(solver, "otimizar", lambda *a, **k: solver.Saida(solver.ENCONTRADA, ruim))
    monkeypatch.setattr(solver, "estender",
                        lambda *a, **k: solver.Saida(solver.ENCONTRADA, ruim + com_plano.plano[1:]))
    r = planejador.gerar(com_plano)
    conferir(com_plano, r)
    assert r.causa == M.ERRO


def test_plano_adulterado_e_descartado(monkeypatch, com_plano):
    forcar_status(monkeypatch, cp_model.UNKNOWN)
    e = replace(com_plano, plano=[com_plano.plano[0]] * 6)
    r = planejador.gerar(e)
    conferir(e, r)
    assert r.origem == M.ORIGEM_RESERVA


def test_worker_em_processo_separado(com_plano):
    r = cliente.gerar(com_plano)
    conferir(com_plano, r)
    assert r.origem == M.ORIGEM_SOLVER


def test_worker_travado_cai_no_plano(com_plano):
    r = cliente.gerar(com_plano, limite=0.01, margem=-5.0)   # prazo estourado na partida
    conferir(com_plano, r)
    assert r.origem == M.ORIGEM_PLANO and r.causa == M.TEMPO_ESGOTADO


def test_worker_que_quebra_cai_no_plano(monkeypatch, com_plano):
    monkeypatch.setattr(cliente.sys, "executable", "executavel_inexistente")
    r = cliente.gerar(com_plano)
    conferir(com_plano, r)
    assert r.causa == M.ERRO


# --- ajuste manual ------------------------------------------------------------------------

def test_ajuste_manual_valido(com_plano):
    r = planejador.gerar(com_plano)
    m = planejador.verificar_manual(com_plano, {"mesas": [x[::-1] for x in r.rodada["mesas"]],
                                                "folga": None})
    assert m.ok and len(m.plano) == 5


def test_ajuste_manual_com_repeticao_e_recusado(com_plano):
    m = planejador.verificar_manual(
        com_plano, {"mesas": [list(p) for p in com_plano.proibidos], "folga": None})
    assert not m.ok and "repetido" in " ".join(m.mensagens)
