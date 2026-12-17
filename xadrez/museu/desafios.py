"""Cadastro dos desafios: leitura, conferência com python-chess e visões públicas.

A árvore de solução alterna lances do visitante e respostas do adversário, em SAN:

    {"Nxg6": {"hxg6": {"Qxh8": {}}}}

- Num nó do visitante, toda chave é aceita como correta.
- Num nó do adversário, o servidor joga a primeira chave; as demais são variantes,
  mostradas depois do acerto.
- `exigidos` é quantos lances o visitante precisa encontrar. O resto da árvore é
  demonstração (por exemplo, os mates depois do lance-chave de um mate em dois).

Nada daqui sai do servidor antes do acerto, exceto o que `publico()` devolve.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

try:
    import chess
except ImportError:      # instalação antiga sem python-chess: o resto do site continua
    chess = None

ARQUIVO = Path(__file__).with_name("desafios.json")
LADOS = {"brancas": True, "pretas": False}
TIPOS = {"lance", "mate_em_2"}


class ErroDesafio(Exception):
    pass


@dataclass(frozen=True)
class Desafio:
    id: str
    titulo: str
    personalidade: str
    adversario: str | None
    contexto: str
    enunciado: str
    fen: str
    lado: str
    dificuldade: int
    pontos_base: int
    exigidos: int
    solucao: dict
    explicacao: str
    ressalva: str
    fonte: str
    tipo: str = "lance"

    # -- árvore -----------------------------------------------------------------------
    def tabuleiro(self, lances: list[str] = ()) -> "chess.Board":
        b = chess.Board(self.fen)
        for san in lances:
            b.push_san(san)
        return b

    def no(self, lances: list[str]) -> dict:
        n = self.solucao
        for san in lances:
            n = n[san]
        return n

    def linha_principal(self) -> list[str]:
        linha, n = [], self.solucao
        while n:
            san = next(iter(n))
            linha.append(san)
            n = n[san]
        return linha

    def caminhos(self) -> list[list[str]]:
        """Todos os caminhos da raiz às folhas; o primeiro é a linha principal."""
        def descer(n, feito):
            if not n:
                return [feito]
            return [c for san, filho in n.items() for c in descer(filho, feito + [san])]
        return descer(self.solucao, [])

    # -- visões ------------------------------------------------------------------------
    def publico(self) -> dict:
        """O que o visitante vê antes de resolver. Nunca inclui a solução."""
        return {"id": self.id, "titulo": self.titulo, "personalidade": self.personalidade,
                "adversario": self.adversario, "contexto": self.contexto,
                "enunciado": self.enunciado, "lado": self.lado,
                "dificuldade": self.dificuldade, "exigidos": self.exigidos}

    def revelar(self) -> dict:
        """Depois do acerto: explicação, variantes numeradas e posições da demonstração."""
        inicio = self.tabuleiro()
        b, demo = inicio.copy(), [{"fen": inicio.fen(), "uci": None, "san": None}]
        for san in self.linha_principal():
            m = b.parse_san(san)
            b.push(m)
            demo.append({"fen": b.fen(), "uci": m.uci(), "san": san})
        return {"explicacao": self.explicacao, "ressalva": self.ressalva, "fonte": self.fonte,
                "variantes": [_numerar(self, c) for c in self.caminhos()],
                "demonstracao": demo, "mate": self.tipo == "mate_em_2"}


def _numerar(d: Desafio, caminho: list[str]) -> str:
    b = d.tabuleiro()
    lances = []
    for san in caminho:
        m = b.parse_san(san)
        lances.append(m)
        b.push(m)
    return d.tabuleiro().variation_san(lances)


# --- leitura e conferência -----------------------------------------------------------------

def carregar(arquivo: Path | str = ARQUIVO) -> tuple[list[Desafio], list[str]]:
    """Desafios ativos e válidos, na ordem do arquivo, e a lista de problemas encontrados.

    Um desafio inválido fica de fora (e é relatado); nunca derruba o museu inteiro.
    """
    if chess is None:
        return [], ["python-chess não está instalado"]
    dados = json.loads(Path(arquivo).read_text(encoding="utf-8"))
    validos, problemas, vistos = [], [], set()
    for bruto in dados.get("desafios", []):
        ident = str(bruto.get("id", "?"))
        if not bruto.get("ativo", False):
            continue
        try:
            if ident in vistos:
                raise ErroDesafio("identificador repetido")
            d = _montar(bruto)
            conferir(d)
        except (ErroDesafio, KeyError, TypeError, ValueError) as exc:
            problemas.append(f"{ident}: {exc}")
            continue
        vistos.add(ident)
        validos.append(d)
    return validos, problemas


def _montar(x: dict) -> Desafio:
    texto = lambda k: str(x[k]).strip()
    d = Desafio(
        id=texto("id"), titulo=texto("titulo"), personalidade=texto("personalidade"),
        adversario=(str(x["adversario"]).strip() or None) if x.get("adversario") else None,
        contexto=texto("contexto"), enunciado=texto("enunciado"), fen=texto("fen"),
        lado=texto("lado"), dificuldade=int(x["dificuldade"]),
        pontos_base=int(x.get("pontos_base") or 0), exigidos=int(x["exigidos"]),
        solucao=x["solucao"], explicacao=texto("explicacao"),
        ressalva=str(x.get("ressalva") or "").strip(), fonte=str(x.get("fonte") or "").strip(),
        tipo=str(x.get("tipo") or "lance"))
    if not all((d.id, d.titulo, d.personalidade, d.enunciado, d.explicacao)):
        raise ErroDesafio("campo obrigatório vazio")
    return d


def conferir(d: Desafio) -> None:
    """Confere posição, lado, árvore e lances exigidos. Levanta ErroDesafio."""
    if d.lado not in LADOS:
        raise ErroDesafio(f"lado inválido: {d.lado}")
    if d.tipo not in TIPOS:
        raise ErroDesafio(f"tipo inválido: {d.tipo}")
    if not 1 <= d.dificuldade <= 3:
        raise ErroDesafio("dificuldade deve ser 1, 2 ou 3")
    if d.pontos_base < 0:
        raise ErroDesafio("pontos_base negativo")
    try:
        b = chess.Board(d.fen)
    except ValueError as exc:
        raise ErroDesafio(f"FEN inválida: {exc}") from None
    if not b.is_valid():
        raise ErroDesafio(f"posição ilegal: {b.status()!r}")
    if b.turn != LADOS[d.lado]:
        raise ErroDesafio(f"a FEN indica que jogam as {'brancas' if b.turn else 'pretas'}")
    if not isinstance(d.solucao, dict) or not d.solucao:
        raise ErroDesafio("solução vazia")
    if d.exigidos < 1:
        raise ErroDesafio("exigidos deve ser ao menos 1")
    _conferir_no(b, d.solucao, visitante=True, achados=0, exigidos=d.exigidos)
    if d.tipo == "mate_em_2":
        _conferir_mate_em_2(b, d.solucao)


def _conferir_no(b, no, visitante: bool, achados: int, exigidos: int) -> None:
    if not isinstance(no, dict):
        raise ErroDesafio("árvore malformada")
    if not no and achados < exigidos and not b.is_checkmate():
        raise ErroDesafio(f"a linha termina antes dos {exigidos} lances exigidos")
    for san, filho in no.items():
        try:
            m = b.parse_san(san)
        except ValueError:
            raise ErroDesafio(f"lance ilegal {san!r} em {b.fen()}") from None
        if b.san(m) != san:      # forma canônica: a comparação é por texto
            raise ErroDesafio(f"escreva {b.san(m)!r} em vez de {san!r}")
        b.push(m)
        _conferir_no(b, filho, not visitante, achados + visitante, exigidos)
        b.pop()


def _conferir_mate_em_2(b, solucao: dict) -> None:
    """Mate em dois: cada chave cobre toda defesa legal, e cada resposta é mate."""
    for chave, defesas in solucao.items():
        b.push_san(chave)
        if b.is_checkmate():
            raise ErroDesafio(f"{chave} já é mate em um")
        legais = {b.san(m) for m in b.legal_moves}
        if set(defesas) != legais:
            raise ErroDesafio(f"defesas após {chave}: faltam {sorted(legais - set(defesas))}")
        for defesa, mates in defesas.items():
            b.push_san(defesa)
            for mate in mates:
                b.push_san(mate)
                if not b.is_checkmate():
                    raise ErroDesafio(f"{chave} {defesa} {mate} não é mate")
                b.pop()
            if not mates:
                raise ErroDesafio(f"sem mate após {chave} {defesa}")
            b.pop()
        b.pop()
