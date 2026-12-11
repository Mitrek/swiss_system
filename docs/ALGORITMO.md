# Algoritmo

## 1. O problema

Jogadores são vértices; confrontos ainda não realizados são arestas. Uma rodada é um
emparelhamento perfeito, com uma folga se o número for ímpar. Concluir o torneio exige que as
rodadas restantes sejam emparelhamentos **disjuntos entre si**.

Um sistema que olha só a rodada atual pode escolher um emparelhamento válido que destrói todos os
seguintes. Exemplo, testado em `test_armadilha_apos_quarta_rodada_e_recusada`: dez jogadores em
dois grupos de cinco, que só se enfrentaram entre grupos por quatro rodadas. Uma quinta rodada
entre grupos é válida, mas esgota os confrontos cruzados. Restam dois grupos fechados de cinco,
número ímpar, e a sexta rodada não existe.

## 2. Modelo

Variáveis, para cada rodada restante `r` e par `{i, j}` ainda não realizado:

- `w[i,j]`: na rodada atual, `i` de brancas contra `j`
- `x[r,{i,j}]`: confronto em rodada futura, sem cor
- `f[r,i]`: folga, se o número for ímpar

Restrições obrigatórias:

- cada jogador ativo aparece exatamente uma vez por rodada;
- cada par aparece no máximo uma vez no torneio;
- a política de W.O. administrativo é respeitada.

Nada se presume sobre resultados futuros: as rodadas seguintes só têm restrições de viabilidade.

## 3. Objetivos, em ordem hierárquica

O ótimo de cada etapa vira restrição da seguinte, o que evita calibrar pesos.

| # | Objetivo | Cálculo |
|---|---|---|
| 1 | Ordem do W.O. administrativo | posição do escolhido na ordem regulamentar |
| 2 | Violações graves de cor | 3ª cor seguida ou desequilíbrio ≥ 3 |
| 3 | Proximidade de pontos | soma dos quadrados das diferenças |
| 4 | Maior desequilíbrio individual de cores | máximo de brancas menos pretas |
| 5 | Equilíbrio geral de cores | soma dos quadrados dos desequilíbrios |
| 6 | Alternância | cores repetidas em relação à partida anterior |
| 7 | Metade superior × inferior | afastamento do ideal suíço no grupo de pontuação |
| 8 | Sorteio | desempate reproduzível |

Na primeira rodada as etapas 2 a 6 empatam, e a 7 produz o emparceiramento suíço clássico.

**Por que cores graves antes dos pontos.** Medido em 360 torneios por configuração (11, 12 e 13
jogadores):

| | Diferença média de pontos, 12 jogadores | Jogadores com 3 cores seguidas (total) |
|---|---|---|
| Cores graves primeiro (adotado) | 0,397 | 0 |
| Pontos primeiro | 0,391 | 99 |

O custo é de seis milésimos de ponto. É também a ordem da FIDE.

## 4. Como uma rodada é gerada

1. **Caminho rápido.** Otimiza a rodada isolada e procura uma extensão até o fim. Se existe, o
   resultado é também o ótimo do problema completo, porque a rodada isolada é uma relaxação dele.
2. **Modelo conjunto.** Se não há extensão, resolve a rodada atual e todas as futuras juntas.
3. **Contingência**, por timeout ou erro: o plano armazenado.
4. **Reserva**, se não há plano: busca com retrocesso em Python puro.

Toda solução passa pelo validador independente, e a confirmação valida de novo dentro da
transação. `test_caminho_rapido_equivale_ao_modelo_conjunto` compara 1 e 2.

| Situação | Significado |
|---|---|
| `OTIMA` | Ótimo comprovado em todas as etapas |
| `VALIDA_SEM_GARANTIA` | Válida; veio do plano, do reserva, de ajuste manual ou de tempo esgotado |
| `TEMPO_ESGOTADO` | Nenhuma solução nova no prazo. **Não prova nada.** |
| `INVIAVEL_COMPROVADA` | Prova do CP-SAT ou busca exaustiva |
| `ERRO_INTERNO` | Falha do programa |

Se o otimizador declarar inviável um problema que tem plano válido em mãos, há contradição: trata-se
como erro interno e usa-se o plano.

## 5. O que está garantido

**Enquanto jogadores e regras não mudam, o torneio termina.** Cada rodada só é confirmada com um
plano completo gravado na mesma transação. Resultados não invalidam o plano, que só depende de
quem já enfrentou quem. A exceção é a confirmação "sem garantia", expressamente autorizada.

**Com 12 jogadores, 7 rodadas e sem mudanças, nem existe beco sem saída.** Qualquer sequência de
rodadas válidas pode ser completada:

> Após `k ≤ 6` rodadas, o grafo dos confrontos restantes é regular de grau `d = 11 − k ≥ 5`. Se não
> houvesse emparelhamento perfeito, pelo teorema de Tutte existiria um conjunto `S` de `s` vértices
> cuja remoção deixa mais de `s` componentes ímpares; por paridade, ao menos `s + 2`.
> Se `s = 0`, uma componente ímpar 5-regular, ou de grau ímpar, é impossível; para grau par, as
> componentes têm ao menos 7 vértices e duas não cabem em 12.
> Se `1 ≤ s ≤ 4`, cada vértice fora de `S` tem ao menos `5 − s` vizinhos na própria componente, que
> por isso tem ao menos `6 − s` vértices (arredondado para ímpar). As `s + 2` componentes exigiriam
> ao menos 15, 20, 15 e 18 vértices, mas restam 11, 10, 9 e 8.
> Se `s = 5`, as sete componentes seriam vértices isolados, com ao menos `7d` arestas até `S`, que
> comporta no máximo `5d`. Se `s ≥ 6`, seriam ao menos 8 componentes em no máximo 6 vértices. ∎

Para 11 jogadores com no máximo uma folga cada, basta tratar a folga como um 12º jogador. Para 13,
o grafo com 14 vértices tem grau ao menos 7, e vale o teorema de Dirac.

**Onde há risco de verdade: mudanças no elenco.** Desistências tiram opções e podem tornar a
conclusão impossível, qualquer que seja o algoritmo. O sistema verifica a viabilidade a cada
mudança, avisa na hora e oferece alternativas: reduzir rodadas, permitir W.O. repetido, liberar
confrontos decididos por W.O., autorizar o mínimo de repetições ou montar a rodada à mão.

## 6. W.O. administrativo

Ordem: menos partidas disputadas › mais pontos › maior rating › sorteio.

Com a regra **literal**, o maior rating folga na 1ª rodada, passa a ter menos partidas que todos e
folga em todas as outras: 7 pontos em 7 sem jogar (`test_regra_literal_repete_o_mesmo_jogador`).
Por isso o torneio usa **máximo de um por jogador**.

Outro efeito do primeiro critério: quem **vence por ausência do adversário** também fica com menos
partidas e tende a receber o W.O. administrativo seguinte, somando dois pontos sem jogar. A política
de máximo um não impede isso, pois conta apenas os W.O. administrativos.

## 7. Classificação

Pontos › confronto direto › Buchholz com corte › Buchholz › vitórias disputadas › vitórias de pretas
disputadas › sorteio. Segue o FIDE Handbook C.07, vigente desde 01/03/2026.

**Confronto direto** (art. 6), recalculado para cada grupo empatado:

- só partidas disputadas; W.O. não conta;
- se todos se enfrentaram, vale o minitorneio, reaplicado a cada subgrupo que continuar empatado;
- se faltam confrontos, só se destaca quem lideraria com **qualquer** resultado nas partidas que
  faltam; os demais passam ao critério seguinte;
- repetições autorizadas entram pela média.

**Rodadas não disputadas** (art. 16):

| Caso | No Buchholz do próprio jogador | Para os adversários dele |
|---|---|---|
| W.O. administrativo | adversário fictício com a mesma pontuação, até o teto de ½ ponto por rodada | conta 1 ponto |
| Vitória ou derrota por W.O. | idem, com teto na pontuação do adversário escalado | conta 1 ou 0 |
| Ausência, com retorno | idem, teto de ½ ponto por rodada | conta 0 |
| Desistência | idem | cada rodada conta como empate |

**Corte:** descarta-se a menor contribuição; quem tem rodada voluntariamente não disputada descarta
primeiro a menor dessas (art. 16.5).

Durante o torneio, uma ausência é tratada como desistência até o jogador voltar a jogar.

## 8. Resultados medidos

10.000 torneios completos (sementes 200000 a 209999), em 11/12/2026, Python 3.14, i5-12400.
Relatório em `relatorios/simulacao_intensivo.json`.

| | |
|---|---|
| Violações de regra | **0** |
| Rodadas geradas | 69.990 |
| Rodadas pelo otimizador, todas com ótimo comprovado | 41.999 |
| Rodadas pelo plano de contingência (falha provocada) | 4.987 |
| Rodadas montadas ao acaso por um "organizador sem antecipação" | 23.004 |
| Becos sem saída que esse organizador teria criado, recusados pelo motor | 201 |
| Vezes em que foi preciso o modelo conjunto | 83 |
| Mudanças de elenco | 9.662 |
| Tempo por rodada: mediana / 99% / máximo | 0,03 s / 0,10 s / 0,14 s |

Nesta bateria, sem contar o subprocesso (cerca de 0,6 s a mais na aplicação).

**Os 201 becos sem saída ocorreram todos na escolha da 5ª rodada**, em torneios de 7 a 10
jogadores. É o momento em que sistemas sem antecipação costumam travar.

**Em 10 torneios a 7ª rodada ficou impossível**, sempre depois de desistências que reduziram o
grupo a 7 ou 8 jogadores. As dez provas foram conferidas por busca exaustiva, sem o OR-Tools. Esses
torneios terminaram com seis rodadas. Enquanto restaram 9 jogadores ou mais, não houve nenhum caso.

**Qualidade**, em 1.685 torneios sem interferência: 94% dos confrontos com diferença de até um ponto
e meio; desequilíbrio de cores nunca maior que 2; quatro jogadores com três cores seguidas.

