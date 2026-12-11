"""Torneios completos e testes de mutação do próprio simulador."""
import pytest

from xadrez import classificacao, simulador
from xadrez.motor import contingencia, planejador, solver


@pytest.mark.parametrize("cenario", simulador.CENARIOS)
def test_cenarios(cenario):
    for s in range(15):
        r = simulador.simular(s, cenario=cenario)
        assert r["erros"] == [], r


@pytest.mark.parametrize("estilo", simulador.ESTILOS)
@pytest.mark.parametrize("n", [11, 12, 13])
def test_estilos_e_tamanhos(estilo, n):
    r = simulador.simular(77, cenario="normal", estilo=estilo, n=n)
    assert r["erros"] == [] and r["rodadas_jogadas"] == 7


def test_reproduzivel():
    a, b = simulador.simular(42), simulador.simular(42)
    assert [[(p.brancas, p.pretas, p.resultado) for p in r.partidas] for r in a["torneio"].rodadas] \
        == [[(p.brancas, p.pretas, p.resultado) for p in r.partidas] for r in b["torneio"].rodadas]


# Mutações: com defeitos propositais, o simulador TEM de acusar erro.

def test_mutacao_confrontos_repetidos(monkeypatch):
    original = solver._Modelo.__init__

    def sem_memoria(self, estado, *a, **k):
        estado.proibidos.clear()
        original(self, estado, *a, **k)
    monkeypatch.setattr(solver._Modelo, "__init__", sem_memoria)
    monkeypatch.setattr(planejador, "validar", lambda *a: [])
    achou = [simulador.simular(s, cenario="normal", n=8)["erros"] for s in range(5)]
    assert any("repetido" in str(e) for e in achou)


def test_mutacao_plano_incompleto(monkeypatch):
    original = planejador._aceitar

    def truncar(*a, **k):
        r = original(*a, **k)
        r.plano = r.plano[:-1]
        return r
    monkeypatch.setattr(planejador, "_aceitar", truncar)
    assert "esperadas" in str(simulador.simular(1, cenario="normal")["erros"])


@pytest.mark.parametrize("campo", ["buchholz", "buchholz_corte", "vitorias", "vitorias_pretas",
                                   "pontos"])
def test_mutacao_classificacao(monkeypatch, campo):
    original = classificacao.calcular

    def adulterar(t):
        linhas = original(t)
        setattr(linhas[0], campo, getattr(linhas[0], campo) + 1)
        return linhas
    monkeypatch.setattr(simulador, "calcular", adulterar)
    assert simulador.simular(1, cenario="normal")["erros"]


def test_mutacao_confronto_direto(monkeypatch):
    original = classificacao.confronto_direto
    monkeypatch.setattr(classificacao, "confronto_direto",
                        lambda t, g: original(t, g)[::-1])
    assert any(simulador.simular(s, cenario="normal")["erros"] for s in range(5))


def test_mutacao_contingencia_inoperante(monkeypatch):
    monkeypatch.setattr(contingencia, "plano_valido", lambda e: False)
    achou = [simulador.simular(s, cenario="falhas_solver")["erros"] for s in range(4)]
    assert any("contingência" in str(e) for e in achou)
