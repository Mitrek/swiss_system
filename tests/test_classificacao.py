"""Classificação e desempates com valores calculados à mão."""
from xadrez import arbitragem, conferencia
from xadrez.classificacao import calcular, confronto_direto
from xadrez.dominio import (Jogador, Partida, Rodada, Torneio, formatar_decimal,
                            formatar_pontos)


def montar(n, rodadas, total=None, **kw):
    """rodadas: lista de (partidas, folga); partida = (brancas, pretas, resultado)."""
    t = Torneio(total_rodadas=total or len(rodadas),
                jogadores={i: Jogador(i, f"J{i}", 1500) for i in range(1, n + 1)}, **kw)
    t.rodadas = [Rodada(k, [Partida(*p) for p in ps], folga)
                 for k, (ps, folga) in enumerate(rodadas, 1)]
    return t


def por_id(t):
    linhas = calcular(t)
    assert conferencia.conferir(t, linhas) == []     # segunda implementação concorda
    return {x.id: x for x in linhas}, [x.id for x in linhas]


def test_caso_simples():
    t = montar(4, [([(1, 2, "1-0"), (3, 4, "1/2")], None),
                   ([(3, 1, "1-0"), (4, 2, "0-1")], None),
                   ([(1, 4, "1-0"), (2, 3, "1/2")], None)])
    x, ordem = por_id(t)
    assert {i: ln.pontos for i, ln in x.items()} == {1: 4, 2: 3, 3: 4, 4: 1}
    assert ordem == [3, 1, 2, 4]                    # 3 venceu o confronto direto com 1
    assert x[1].definido_por == "confronto_direto"
    assert {i: ln.buchholz for i, ln in x.items()} == {1: 8, 2: 9, 3: 8, 4: 11}
    assert {i: ln.buchholz_corte for i, ln in x.items()} == {1: 7, 2: 8, 3: 7, 4: 8}
    assert (x[2].vitorias, x[2].vitorias_pretas, x[2].empates, x[2].derrotas) == (1, 1, 1, 1)
    assert (x[1].brancas, x[1].pretas) == (2, 1)


def test_buchholz_com_wo_administrativo():
    t = montar(3, [([(2, 3, "1-0")], 1), ([(3, 1, "1/2")], 2), ([(1, 2, "0-1")], 3)])
    x, ordem = por_id(t)
    assert {i: ln.pontos for i, ln in x.items()} == {1: 3, 2: 6, 3: 3}
    # 1: fictício min(3, teto 3)=3 + adversários 3 + 6; 2: teto 3, e não 6
    assert (x[1].buchholz, x[2].buchholz, x[3].buchholz) == (12, 9, 12)
    assert (x[1].buchholz_corte, x[2].buchholz_corte) == (9, 6)
    assert x[2].vitorias == 2 and x[2].folgas == 1      # W.O. não é vitória disputada
    assert ordem[0] == 2 and x[ordem[2]].definido_por == "sorteio"


def test_buchholz_com_wo_por_ausencia():
    t = montar(4, [([(1, 2, "WO-B"), (3, 4, "1-0")], None),
                   ([(1, 3, "1-0"), (4, 2, "1/2")], None)])
    x, _ = por_id(t)
    assert (x[1].buchholz, x[1].buchholz_corte) == (3, 2)
    # 2 faltou (rodada voluntária): o corte recai sobre ela
    assert (x[2].buchholz, x[2].buchholz_corte) == (2, 1)
    assert x[1].vitorias == 1 and x[1].wo_ganhos == 1 and x[2].wo_perdidos == 1
    assert (x[1].brancas, x[2].pretas) == (1, 1)        # W.O. não conta cor


def test_desistente_vale_empates_para_os_adversarios():
    # 4 joga a 1ª e some nas 2ª e 3ª: pontuação ajustada = 0 + 1 + 1 meios-pontos
    t = montar(4, [([(1, 4, "1-0"), (2, 3, "1/2")], None),
                   ([(1, 2, "1/2")], 3),
                   ([(1, 3, "1/2")], 2)])
    x, _ = por_id(t)
    assert x[4].pontos == 0
    assert x[1].buchholz == 2 + x[2].pontos + x[3].pontos


def test_ausencia_seguida_de_retorno_nao_vira_empate():
    # 4 falta à 2ª, mas volta na 3ª: a ausência vale zero mesmo
    t = montar(4, [([(1, 4, "1-0"), (2, 3, "1/2")], None),
                   ([(1, 2, "1/2")], 3),
                   ([(4, 3, "1-0"), (1, 2, "1/2")], None)], )
    x, _ = por_id(t)
    assert x[1].buchholz == 2 + 2 * x[2].pontos         # ajustada de 4 = 2


def test_wo_duplo():
    t = montar(2, [([(1, 2, "WO-D")], None)])
    x, _ = por_id(t)
    assert x[1].pontos == x[2].pontos == 0 and x[1].wo_perdidos == x[2].wo_perdidos == 1


# --- confronto direto entre três ou mais --------------------------------------------------

def test_direto_tres_todos_se_enfrentaram():
    t = montar(3, [([(1, 2, "1-0")], None), ([(2, 3, "1-0")], None), ([(1, 3, "1-0")], None)])
    assert confronto_direto(t, [1, 2, 3]) == [[1], [2], [3]]


def test_direto_ciclo_permanece_empatado():
    t = montar(3, [([(1, 2, "1-0")], None), ([(2, 3, "1-0")], None), ([(3, 1, "1-0")], None)])
    assert confronto_direto(t, [1, 2, 3]) == [[1, 2, 3]]


def test_direto_reaplicado_ao_subgrupo():
    # 1 e 2: 2 pts no minitorneio, 3 e 4: 1 pt. Dentro de cada par, decide o confronto
    t = montar(4, [([(1, 2, "0-1"), (3, 4, "0-1")], None),
                   ([(1, 3, "1-0"), (2, 4, "1-0")], None),
                   ([(1, 4, "1-0"), (2, 3, "0-1")], None)])
    assert confronto_direto(t, [1, 2, 3, 4]) == [[2], [1], [4], [3]]


def test_direto_incompleto_nao_decide():
    t = montar(3, [([(1, 2, "1-0")], None)])         # 3 não enfrentou ninguém
    assert confronto_direto(t, [1, 2, 3]) == [[1, 2, 3]]


def test_direto_incompleto_com_lider_garantido():
    # 1 venceu 2 e 3; 2 x 3 não ocorreu: ainda assim 1 lidera em qualquer hipótese
    t = montar(3, [([(1, 2, "1-0")], None), ([(1, 3, "1-0")], None)])
    assert confronto_direto(t, [1, 2, 3]) == [[1], [2, 3]]


def test_direto_ignora_wo():
    t = montar(2, [([(1, 2, "WO-B")], None)])
    assert confronto_direto(t, [1, 2]) == [[1, 2]]


def test_direto_repeticao_autorizada_usa_media():
    t = montar(3, [([(1, 2, "1-0")], None), ([(2, 1, "1-0")], None)])
    assert confronto_direto(t, [1, 2]) == [[1, 2]]


# --- gerais --------------------------------------------------------------------------------

def test_rating_nao_desempata():
    t = montar(2, [([(1, 2, "1/2")], None)])
    a = [x.id for x in calcular(t)]
    t.jogadores[1].rating, t.jogadores[2].rating = 100, 2800
    b = [x.id for x in calcular(t)]
    t.jogadores[1].rating, t.jogadores[2].rating = 2800, 100
    assert a == b == [x.id for x in calcular(t)]


def test_sorteio_estavel_e_dependente_da_semente():
    def ordem(s):
        return [x.id for x in calcular(montar(12, [], semente=s))]
    assert ordem(1) == ordem(1) and ordem(1) != ordem(2)


def test_criterios_configuraveis():
    rodadas = [([(1, 2, "1-0"), (3, 4, "1/2")], None), ([(3, 1, "1-0"), (4, 2, "0-1")], None),
               ([(1, 4, "1-0"), (2, 3, "1/2")], None)]
    t = montar(4, rodadas, criterios=["vitorias"])
    assert [x.id for x in calcular(t)][:2] == [1, 3]   # 2 vitórias x 1


def test_rodada_em_andamento():
    t = montar(4, [([(1, 2, "1-0"), (3, 4, None)], None)], total=3)
    x, ordem = por_id(t)
    assert ordem[0] == 1 and x[3].brancas == 0


def test_formatar_pontos():
    assert [formatar_pontos(k) for k in (0, 1, 2, 5, 14)] == ["0", "½", "1", "2½", "7"]
    assert [formatar_decimal(k) for k in (0, 1, 2, 5, 14)] == ["0", "0,5", "1", "2,5", "7"]


# --- arbitragem ------------------------------------------------------------------------------

def jogs(*ratings):
    return [Jogador(i, str(i), r) for i, r in enumerate(ratings, 1)]


def test_arbitro_par_maior_rating_e_substituto_fora_da_mesa():
    arb, sub = arbitragem.designar(jogs(2000, 1900, 1800, 1700), [(1, 2), (3, 4)], None, {}, 1, 1)
    assert (arb, sub) == (1, 3)         # 2 é adversário do árbitro


def test_arbitro_impar_e_quem_recebeu_wo():
    arb, sub = arbitragem.designar(jogs(2000, 1900, 1800), [(1, 2)], 3, {}, 1, 1)
    assert (arb, sub) == (3, 1)


def test_arbitro_empate_de_rating_decide_pontuacao_e_depois_sorteio():
    js = jogs(2000, 2000, 1500, 1400)
    assert arbitragem.designar(js, [(1, 3), (2, 4)], None, {1: 2, 2: 4}, 1, 1)[0] == 2
    vistos = {arbitragem.designar(js, [(1, 3), (2, 4)], None, {}, s, 1)[0] for s in range(20)}
    assert vistos == {1, 2}


def test_arbitro_da_mesa():
    p = Partida(1, 2)
    assert arbitragem.arbitro_da_mesa(p, 1, [1, 2, 3, 4]) == 3
    assert arbitragem.arbitro_da_mesa(p, 4, [1, 2, 3, 4]) == 4
