"""O validador precisa detectar cada tipo de defeito (testes de mutação)."""
import pytest

from xadrez import validador
from xadrez.dominio import Jogador, Partida, Rodada, Torneio


def erros(ativos, mesas, folga=None, **kw):
    return " ".join(validador.validar_rodada(ativos, mesas, folga, **kw))


def test_rodada_correta():
    assert erros([1, 2, 3, 4], [(1, 2), (3, 4)]) == ""
    assert erros([1, 2, 3], [(1, 2)], 3) == ""


@pytest.mark.parametrize("ativos,mesas,folga,kw,esperado", [
    ([1, 2, 3, 4], [(1, 2), (3, 4)], None, {"proibidos": [(4, 3)]}, "repetido"),
    ([1, 2, 3, 4], [(1, 2), (1, 3)], None, {}, "aparece 2 vezes"),
    ([1, 2, 3, 4], [(1, 2)], None, {}, "sem confronto"),
    ([1, 2], [(1, 1)], None, {}, "si mesmo"),
    ([1, 2], [(1, 9)], None, {}, "não está ativo"),
    ([1, 2, 3], [(1, 2)], None, {}, "Número ímpar"),
    ([1, 2, 3, 4], [(1, 2)], 3, {}, "número par"),
    ([1, 2, 3], [(1, 2)], 2, {}, "aparece 2 vezes"),
    ([1, 2, 3], [(1, 2)], 3, {"ja_folgaram": {3: 1}, "politica_folga": "max_um"}, "já recebeu"),
    ([1, 2, 3], [(1, 2)], 3, {"folgou_por_ultimo": 3, "politica_folga": "nao_consecutivo"},
     "consecutivo"),
    ([1, 2], [(1,)], None, {}, "malformada"),
])
def test_detecta(ativos, mesas, folga, kw, esperado):
    assert esperado in erros(ativos, mesas, folga, **kw)


def test_sequencia_detecta_repeticao_entre_rodadas():
    r = {"mesas": [(1, 2), (3, 4)], "folga": None}
    assert validador.validar_sequencia([1, 2, 3, 4], [r]) == []
    assert "repetido" in " ".join(validador.validar_sequencia([1, 2, 3, 4], [r, r]))


def torneio_base():
    t = Torneio(jogadores={i: Jogador(i, str(i)) for i in (1, 2, 3, 4)})
    t.rodadas = [Rodada(1, [Partida(1, 2, "1-0"), Partida(3, 4, "1/2")]),
                 Rodada(2, [Partida(1, 3, "0-1"), Partida(2, 4, "1-0")])]
    return t


def test_auditoria():
    t = torneio_base()
    assert validador.auditar_torneio(t) == []
    t.rodadas[1].partidas = [Partida(2, 1, "1-0"), Partida(3, 4, "1-0")]
    assert "repetido sem autorização" in " ".join(validador.auditar_torneio(t))
    t.repeticoes_autorizadas = [(1, 2), (3, 4)]
    assert validador.auditar_torneio(t) == []


def test_auditoria_detecta_pendencia_e_sequencia():
    t = torneio_base()
    t.rodadas[0].partidas[0].resultado = None
    assert "pendente" in " ".join(validador.auditar_torneio(t))
    t = torneio_base()
    t.rodadas[1].numero = 3
    assert "sequência" in " ".join(validador.auditar_torneio(t))
    t = torneio_base()
    t.pontos = lambda: {1: 9, 2: 2, 3: 3, 4: 1}
    assert "divergente" in " ".join(validador.auditar_torneio(t))
