# Arquitetura e decisões

## Camadas

```
navegador ── web/ (Flask) ── servicos.py ──┬── persistencia/ (SQLite)
                                           ├── classificacao.py, arbitragem.py
                                           ├── validador.py
                                           └── motor/cliente ══ subprocesso ══ motor/worker
                                                                  planejador → solver (CP-SAT)
                                                                             → reserva (Python)
```

| Módulo | Responsabilidade |
|---|---|
| `dominio.py` | Jogador, Partida, Rodada, Torneio; pontos em meios-pontos |
| `motor/solver.py` | Modelo CP-SAT |
| `motor/planejador.py` | Gera a rodada e o plano; verifica ajustes; calcula alternativas |
| `motor/contingencia.py` | Plano armazenado e reserva, sem depender do OR-Tools |
| `motor/reserva.py` | Busca com retrocesso em Python puro |
| `motor/cliente.py`, `worker.py` | Execução em subprocesso, JSON na entrada e na saída |
| `validador.py` | Regras obrigatórias reimplementadas, sem importar o motor |
| `classificacao.py` | Pontuação e desempates FIDE |
| `conferencia.py` | Segunda implementação da classificação, só para testes |
| `servicos.py` | Casos de uso e transações |
| `simulador.py` | Torneios completos, reproduzíveis por semente |
| `persistencia/` | Esquema, transações, backups, registro de torneios e senha |
| `web/` | Rotas, templates e estáticos |
| `museu/` | Minigame do museu: desafios, regras, pontuação e banco próprio (`instance/museu.db`) |

## Decisões

**CP-SAT em subprocesso.** Custa cerca de 0,6 s por rodada. Em troca, o tempo limite é rígido
(o processo é morto) e uma queda nativa da biblioteca não derruba o site. O primeiro
carregamento depois de ligar o computador levou 10 s; por isso o servidor aquece o otimizador
ao iniciar e o prazo do subprocesso tem 30 s de margem.

**Um arquivo SQLite por torneio.** Isola a demonstração e os torneios antigos, e torna o backup
uma cópia de arquivo. O custo é não haver consulta entre torneios.

**Versão do torneio.** Toda alteração incrementa um contador. A prévia guarda a versão em que foi
calculada; confirmar exige a mesma versão. Isso resolve cliques duplicados, duas abas abertas e
alterações durante o cálculo. O telão usa a mesma versão como ETag.

**Revisão por partida.** O lançamento informa a revisão que a tela exibia. Se outro aparelho
alterou antes, é recusado. Repetir o mesmo resultado é aceito sem efeito.

**Cálculo fora da transação.** Segurar o banco durante o otimizador travaria o lançamento de
resultados.

**WAL + `synchronous=FULL`.** Resiste a encerramento forçado e a queda de energia. O teste
`test_servidor_real_sobrevive_a_queda` mata o servidor após cada uma das sete publicações.

**Consulta periódica no telão** (3 s) em vez de WebSocket: mais simples e se recupera sozinha.

**Sem framework de JavaScript.** Depois de cada lançamento, a página busca o próprio conteúdo
atualizado no servidor; a lógica fica toda em Python.

**Museu isolado do torneio.** `xadrez/museu/` não importa `servicos`, `persistencia` nem `motor`,
e grava só em `instance/museu.db`, pelo seu próprio `Museu.transacao()`. Sessão, tempo e pontos
ficam no servidor; o navegador envia apenas o lance. Se python-chess faltar, o museu fica
indisponível e o resto do site continua. Detalhes em [MUSEU.md](MUSEU.md).

## Segurança

Proteção básica, para rede local confiável: senha com hash, sessão assinada, CSRF em toda
escrita, CSP sem scripts externos. A senha inicial só pode ser criada no próprio computador. Não
há HTTPS: quem controla a rede pode interceptar a senha. Não exponha a porta à internet.

## Premissas adotadas

| Tema | Premissa |
|---|---|
| Ausência dupla | Resultado "W.O. duplo" (0–0), para a rodada não ficar presa |
| Confronto decidido por W.O. | Conta como já realizado e não se repete; liberar exige autorização |
| W.O. de ausência | Não conta cor, partida disputada nem confronto direto |
| Chegada tardia ou ausência | 0 ponto nas rodadas perdidas |
| Desistência com partida pendente | O adversário vence por W.O. |
| Substituto do árbitro | Nunca o adversário do árbitro |
| Sorteios | Reproduzíveis: dependem da semente do torneio e da finalidade |
| Autorização de repetição | Vale uma vez; depois o par volta a ser proibido |
