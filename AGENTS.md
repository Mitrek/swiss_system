# Regras do projeto

A confiabilidade do emparceiramento vem antes de qualquer outra coisa. É preferível um
emparceiramento pior a um torneio interrompido.

## Invariantes: nunca quebrar

1. **Nenhuma rodada é confirmada sem plano validado** para todas as restantes, exceto com
   autorização expressa do organizador, justificada e registrada.
2. **Timeout não é prova de impossibilidade.** Só `INFEASIBLE` do CP-SAT ou busca exaustiva
   completa geram `INVIAVEL_COMPROVADA`.
3. **`xadrez/validador.py` não importa nada de `xadrez/motor/`.** `xadrez/conferencia.py` não
   importa nada de `xadrez/classificacao.py`. A independência é o que os torna úteis.
4. **Regra obrigatória nunca é relaxada em silêncio:** confronto repetido, política de W.O. e
   número de rodadas só mudam por ação do organizador.
5. **Cor e diferença de pontuação nunca impedem uma rodada.** São objetivos, não restrições.
6. **Resultados e confrontos de rodadas publicadas não mudam automaticamente.**
7. **Pontos são inteiros em meios-pontos** (2/1/0). Só a interface converte.
8. **Rating não desempata a classificação.**
9. **O CP-SAT roda em subprocesso** com tempo limite. Código do site não importa
   `motor.solver` nem `motor.planejador`.
10. **Escrita no banco só em `Banco.transacao()`**, e toda mudança chama `nova_versao()`.
11. **Nenhum recurso externo:** sem CDN, fonte ou serviço da internet.
12. **O museu (`xadrez/museu/`) não toca no torneio:** não importa `servicos`, `persistencia`
    nem `motor`; escreve só em `instance/museu.db`, em `Museu.transacao()`. Soluções nunca
    saem do servidor antes do acerto.

## Decisões do organizador

- W.O. administrativo: **máximo de um por jogador**, mantida a ordem dos critérios
  (menos partidas › mais pontos › maior rating › sorteio). A regra literal continua
  disponível em Configurações.

## Ao alterar

- Motor, validador ou classificação: rode `pytest` **e** o simulador intensivo.
- Falha no simulador: reproduza com `--reproduzir SEMENTE` antes de corrigir.
- Novo tipo de resultado: `dominio.PONTOS`, `validador._PONTOS`, `conferencia._PTS` e o
  `CHECK` de `schema.sql`. A duplicação é proposital.
- Mudança no esquema: incremente `VERSAO_ESQUEMA` e escreva a migração.
- Nunca declare que os testes passaram sem executá-los.
- Desafios do museu: só posições e soluções conferidas no projeto da exposição; na dúvida,
  `"ativo": false`. Veja `docs/MUSEU.md`.

Código, interface e documentação em português. Identificadores sem acento.
