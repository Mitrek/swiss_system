"""Simulador de torneios completos, reproduzível por semente.

    python -m xadrez.simulador --modo rapido
    python -m xadrez.simulador --modo intensivo
    python -m xadrez.simulador --reproduzir 123456
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from . import conferencia, dominio as D, validador
from .arbitragem import designar
from .classificacao import calcular
from .dominio import Jogador, Partida, Rodada, Torneio, par
from .estado import montar_estado
from .motor import modelos as M

ESTILOS = ("aleatorio", "rating", "empates", "parelhos", "dominante", "wo_frequente")
CENARIOS = ("normal", "desistencias", "entra_e_sai", "falhas_solver",
            "organizador_adverso", "apertado")
# cenários em que a qualidade medida é a do otimizador, sem interferência
CENARIOS_QUALIDADE = ("normal",)


def cenario_da_semente(semente: int) -> dict:
    """A semente determina tudo: basta ela para reproduzir a simulação."""
    rng = random.Random(semente)
    c = {"semente": semente, "n": rng.choice((11, 12, 13)),
         "estilo": rng.choice(ESTILOS), "cenario": rng.choice(CENARIOS), "rodadas": 7}
    if c["cenario"] == "apertado":      # quase todos contra todos: becos sem saída fáceis
        c["n"] = rng.choice((7, 8, 9, 10))
    return c


def _sortear_resultado(rng, estilo, jb, jp):
    if estilo == "wo_frequente" and rng.random() < 0.15:
        return rng.choice((D.WO_BRANCAS, D.WO_PRETAS, D.WO_DUPLO))
    if rng.random() < 0.01:
        return rng.choice((D.WO_BRANCAS, D.WO_PRETAS))
    if estilo == "dominante":            # o maior rating sempre vence
        return D.BRANCAS if jb.rating > jp.rating else D.PRETAS
    empate = {"empates": 0.75, "parelhos": 0.4}.get(estilo, 0.15)
    if rng.random() < empate:
        return D.EMPATE
    p = 0.5
    if estilo == "rating":
        p = 1 / (1 + 10 ** ((jp.rating - jb.rating) / 400))
    return D.BRANCAS if rng.random() < p else D.PRETAS


def _rodada_sem_antecipacao(rng, estado):
    """Rodada válida isoladamente, escolhida ao acaso e sem olhar as seguintes.

    Reproduz os sistemas que travam no meio do torneio: aqui, o motor precisa
    recusar as escolhas que levariam a um beco sem saída.
    """
    from .motor import reserva
    so_esta = replace(estado, total_rodadas=estado.rodada, plano=[])
    achou = reserva._buscar(so_esta, time.monotonic() + 1.0, rng)
    return achou[0] if achou else None


def simular(semente: int, observador=None, **forcar) -> dict:
    """Simula um torneio inteiro. `erros` vazio = todas as invariantes mantidas."""
    from .motor import contingencia, planejador

    c = cenario_da_semente(semente) | forcar
    rng = random.Random(semente ^ 0x5EED)
    faixa = (1480, 1520) if c["estilo"] == "parelhos" else (800, 2400)
    t = Torneio(total_rodadas=c["rodadas"], semente=semente, jogadores={
        i: Jogador(i, f"J{i}", rng.randint(*faixa)) for i in range(1, c["n"] + 1)})
    st = Counter()
    erros: list[str] = []
    tempos, difs = [], []
    desequilibrio = 0

    def exigir(lista, contexto):
        erros.extend(f"R{t.numero_proxima}: {contexto}: {e}" for e in lista)

    def checar_plano(estado, rodadas, contexto):
        if len(rodadas) != estado.restantes:
            exigir([f"{len(rodadas)} rodadas, esperadas {estado.restantes}"], contexto)
        anterior = next((j.id for j in estado.jogadores if j.folga_anterior), None)
        exigir(validador.validar_sequencia(
            [j.id for j in estado.jogadores], rodadas, estado.proibidos,
            {j.id: j.folgas for j in estado.jogadores}, anterior,
            estado.politica_folga), contexto)

    while not t.encerrado and not erros:
        # --- mudanças no elenco entre rodadas ---
        if t.rodadas:
            mudou = False
            if c["cenario"] == "desistencias" and rng.random() < 0.3 and len(t.ativos) > 8:
                for j in rng.sample(t.ativos, rng.choice((1, 1, 2))):
                    j.situacao = D.DESISTENTE
                    mudou = True
            if c["cenario"] == "entra_e_sai":
                for j in t.jogadores.values():
                    if j.situacao == D.INATIVO and rng.random() < 0.6:
                        j.situacao, mudou = D.ATIVO, True
                    elif (j.situacao == D.ATIVO and rng.random() < 0.06
                          and len(t.ativos) > 9):
                        j.situacao, mudou = D.INATIVO, True
            if mudou:
                st["mudancas_elenco"] += 1
                r = planejador.planejar(montar_estado(t))
                if r.ok:
                    t.plano = [r.rodada] + r.plano
                    checar_plano(montar_estado(t), t.plano, "replanejamento")
                elif r.situacao == M.INVIAVEL:
                    # alternativa ao organizador: reduzir o número de rodadas
                    st["inviavel_comprovado"] += 1
                    t.plano = []
                    alt = planejador.alternativas(montar_estado(t))
                    novo = alt.get("novo_total")
                    if not novo:
                        st["encerrado_antes"] += 1
                        break
                    t.total_rodadas = novo
                    continue
                else:
                    exigir([f"replanejamento sem solução: {r.situacao}"], "elenco")
                    break

        # --- emparceiramento ---
        estado = montar_estado(t)
        manual = False
        if c["cenario"] == "falhas_solver" and estado.plano and rng.random() < 0.5:
            r = contingencia.recorrer(estado, M.TEMPO_ESGOTADO, [], 2.0)
            if r.origem != M.ORIGEM_PLANO:
                exigir([f"origem {r.origem}"], "contingência não usou o plano")
        else:
            r = None
            if c["cenario"] in ("organizador_adverso", "apertado"):
                for _ in range(4):
                    proposta = _rodada_sem_antecipacao(rng, estado)
                    if proposta is None:
                        break
                    st["ajuste_proposto"] += 1
                    r = planejador.verificar_manual(estado, proposta)
                    if r.ok:
                        manual = True
                        break
                    if r.situacao == M.INVIAVEL:
                        st["beco_sem_saida_evitado"] += 1
                        st[f"beco_evitado_rodada_{estado.rodada}"] += 1
                    r = None
            r = r or planejador.gerar(estado)
        if not r.ok:
            if r.situacao == M.INVIAVEL:
                st["inviavel_comprovado"] += 1
                # só pode acontecer se o elenco mudou; nunca com elenco fixo
                if not st["mudancas_elenco"]:
                    exigir(r.mensagens, "BECO SEM SAÍDA com elenco fixo")
                break
            exigir([r.situacao] + r.mensagens, "sem emparceiramento")
            break
        st["situacao_" + r.situacao] += 1
        st["origem_" + (r.origem or "?")] += 1
        st["modelo_conjunto"] += r.conjunto
        tempos.append(r.tempo)
        checar_plano(estado, [r.rodada] + r.plano, "rodada + plano")
        if erros:
            break

        # --- publica a rodada ---
        pontos = t.pontos()
        if not manual and r.origem == M.ORIGEM_SOLVER:
            difs += [abs(pontos[a] - pontos[b]) for a, b in r.rodada["mesas"]]
        arb, sub = designar(t.ativos, r.rodada["mesas"], r.rodada["folga"], pontos,
                            t.semente, r.rodada["numero"])
        if r.rodada["folga"] is not None and arb != r.rodada["folga"]:
            exigir(["árbitro deveria ser quem recebeu W.O."], "arbitragem")
        if arb is None or arb == sub:
            exigir(["árbitro inválido"], "arbitragem")
        rod = Rodada(r.rodada["numero"], [Partida(a, b, mesa=k) for k, (a, b) in
                                         enumerate(r.rodada["mesas"], 1)],
                     r.rodada["folga"], arb, sub, r.origem, r.situacao)
        t.rodadas.append(rod)
        t.plano = r.plano
        for p in rod.partidas:
            p.resultado = _sortear_resultado(rng, c["estilo"], t.jogadores[p.brancas],
                                             t.jogadores[p.pretas])
        # --- eventual correção de resultado anterior ---
        if rng.random() < 0.1:
            antes = [[par(p.brancas, p.pretas) for p in x.partidas] for x in t.rodadas]
            p = rng.choice(rng.choice(t.rodadas).partidas)
            p.resultado = rng.choice((D.BRANCAS, D.EMPATE, D.PRETAS))
            st["correcoes"] += 1
            if antes != [[par(p.brancas, p.pretas) for p in x.partidas] for x in t.rodadas]:
                exigir(["confrontos mudaram"], "correção")
        exigir(validador.auditar_torneio(t), "auditoria")
        exigir(conferencia.conferir(t, calcular(t)), "classificação")
        if t.politica_folga == D.FOLGA_MAX_UMA and any(v > 1 for v in t.folgas().values()):
            exigir(["mais de um W.O. administrativo"], "folga")
        if observador:
            observador(t)

    cores = t.cores()
    desequilibrio = max((abs(s.count("B") - s.count("P")) for s in cores.values()), default=0)
    tres = sum("BBB" in s or "PPP" in s for s in cores.values())
    return {"semente": semente, **{k: c[k] for k in ("n", "estilo", "cenario")},
            "erros": erros, "rodadas_jogadas": len(t.rodadas), "contadores": dict(st),
            "tempos": tempos, "difs": difs, "desequilibrio": desequilibrio,
            "tres_seguidas": tres, "torneio": t}


def _tarefa(semente: int) -> dict:
    try:
        r = simular(semente)
        r.pop("torneio")
        return r
    except Exception:
        return {"semente": semente, "erros": [traceback.format_exc()], "contadores": {},
                "tempos": [], "difs": [], "desequilibrio": 0, "tres_seguidas": 0,
                "rodadas_jogadas": 0, **{k: v for k, v in cenario_da_semente(semente).items()
                                         if k in ("n", "estilo", "cenario")}}


def executar(n: int, semente: int, processos: int, progresso=True) -> dict:
    inicio = time.time()
    total, falhas, inviaveis = Counter(), [], []
    por_n, por_cenario, por_estilo = Counter(), Counter(), Counter()
    tempos, difs, deseq = [], Counter(), Counter()
    tres = jogadas = 0
    sementes = range(semente, semente + n)
    with ProcessPoolExecutor(processos) as ex:
        for k, r in enumerate(ex.map(_tarefa, sementes, chunksize=10), 1):
            total.update(r["contadores"])
            por_n[r["n"]] += 1
            por_cenario[r["cenario"]] += 1
            por_estilo[r["estilo"]] += 1
            tempos += r["tempos"]
            if r["cenario"] in CENARIOS_QUALIDADE:
                difs.update(r["difs"])
                deseq[r["desequilibrio"]] += 1
                tres += r["tres_seguidas"]
            jogadas += r["rodadas_jogadas"]
            if r["contadores"].get("inviavel_comprovado"):
                inviaveis.append({x: r[x] for x in ("semente", "n", "cenario", "rodadas_jogadas")})
            if r["erros"]:
                falhas.append({x: r[x] for x in ("semente", "n", "estilo", "cenario", "erros")})
            if progresso and (k % max(1, n // 20) == 0 or k == n):
                print(f"  {k}/{n}  falhas={len(falhas)}  {time.time() - inicio:.0f}s", flush=True)
    tempos.sort()

    def pct(q):
        return tempos[min(len(tempos) - 1, math.ceil(q * len(tempos)) - 1)] if tempos else None
    return {
        "simulacoes": n, "semente_inicial": semente, "semente_final": semente + n - 1,
        "duracao_s": round(time.time() - inicio, 1), "processos": processos,
        "python": sys.version.split()[0], "rodadas_geradas": jogadas,
        "total_falhas": len(falhas), "falhas": falhas[:100],
        "tempo_por_rodada_s": {"media": round(statistics.fmean(tempos), 4) if tempos else None,
                               "p50": pct(.5), "p95": pct(.95), "p99": pct(.99), "max": pct(1)},
        "contadores": dict(sorted(total.items())),
        # só após mudança de elenco; com elenco fixo seria contado como falha
        "torneios_com_inviabilidade_comprovada": inviaveis[:100],
        "qualidade_medida_em": list(CENARIOS_QUALIDADE),
        "diferenca_pontos_meios": {str(k): v for k, v in sorted(difs.items())},
        "maior_desequilibrio_cor_por_torneio": {str(k): v for k, v in sorted(deseq.items())},
        "jogadores_com_3_cores_seguidas": tres,
        "por_jogadores": {str(k): v for k, v in sorted(por_n.items())},
        "por_cenario": dict(por_cenario), "por_estilo": dict(por_estilo),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--modo", choices=("rapido", "intensivo"), default="rapido")
    ap.add_argument("--n", type=int, help="quantidade de simulações")
    ap.add_argument("--semente", type=int, default=1)
    ap.add_argument("--processos", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--reproduzir", type=int, metavar="SEMENTE")
    ap.add_argument("--saida", help="arquivo JSON do relatório")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.reproduzir is not None:
        r = simular(a.reproduzir)
        t = r.pop("torneio")
        for rod in t.rodadas:
            print(f"Rodada {rod.numero} folga={rod.folga}: " + "  ".join(
                f"{p.brancas}x{p.pretas}[{p.resultado}]" for p in rod.partidas))
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 1 if r["erros"] else 0
    n = a.n or (200 if a.modo == "rapido" else 10_000)
    print(f"Simulando {n} torneios ({a.processos} processos, sementes {a.semente}..{a.semente+n-1})")
    rel = executar(n, a.semente, a.processos)
    destino = Path(a.saida or f"relatorios/simulacao_{a.modo}.json")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(rel, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in rel.items() if k != "falhas"},
                     ensure_ascii=False, indent=2))
    for f in rel["falhas"][:5]:
        print("FALHA", json.dumps(f, ensure_ascii=False))
    print(f"Relatório: {destino}")
    return 1 if rel["total_falhas"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
