# Museu interativo: Chess Arcade

Minigame para os visitantes da exposição histórica. Cada fase é um problema montado numa mesa
do museu; o visitante encontra o melhor lance pelo celular ou pelo computador da exposição.

| Endereço | O que é | Senha |
|---|---|---|
| `/museu/` | Jogo e ranking TOP 10 | não |

A janela do programa mostra o endereço para outros aparelhos, como
`http://192.168.0.10:8000/museu/`. O telão (`/`) tem um link discreto para o jogo.

## Como funciona

- O visitante digita um apelido (até 16 caracteres) e joga as fases em sequência.
- Toque na peça e depois na casa de destino. O servidor confere o lance; o navegador nunca
  conhece a solução.
- Quando a solução tem mais de um lance, o servidor joga a resposta do adversário e o visitante
  continua.
- Depois de 3 erros na mesma fase, aparece **SKIP** (0 ponto na fase, solução não revelada:
  ela está no verso da ficha da mesa).
- O cronômetro só corre enquanto o visitante pensa; para durante a leitura da solução.
- **RESTART** recomeça do STAGE 1. Sem uso por 5 minutos, o jogo volta à tela inicial.

## Pontuação

Valores em `xadrez/museu/servico.py`, classe `Pontuacao` (um único lugar):

```
pontos da fase = (base + bônus de velocidade) × multiplicador − 100 × erros   (mínimo 0)
```

| Item | Padrão |
|---|---|
| Base | 1.000 (ou `pontos_base` do desafio) |
| Bônus de velocidade | 500 no início, cai em linha reta até 0 em 120 s |
| Multiplicador | dificuldade 1: ×1; 2: ×1,25; 3: ×1,5 |
| Erro | −100 dentro da fase |
| Pular | a partir de 3 erros |

Ranking: maior pontuação › menor tempo › mais problemas resolvidos › quem terminou antes.

## Dados

`instance/museu.db`, separado dos torneios. Guarda apelido, pontos, tempo, acertos, erros e
horários. Não guarda nome, IP nem outro dado pessoal. Para zerar o ranking, feche o programa e
apague `instance/museu.db` (e `museu.db-wal`, se existir).

## Cadastrar ou alterar desafios

Arquivo: `xadrez/museu/desafios.json` (fora da pasta pública). A ordem da lista é a ordem das
fases. Depois de editar, **reinicie o programa** e rode `pytest tests/test_museu.py`.

```json
{
  "id": "einstein_oppenheimer",
  "ativo": true,
  "titulo": "Albert Einstein × Robert Oppenheimer",
  "personalidade": "Albert Einstein",
  "adversario": "Robert Oppenheimer",
  "contexto": "Duas ou três frases para o celular.",
  "enunciado": "Brancas jogam. Como abrir caminho até a torre?",
  "fen": "r1bqkb1r/2p1n2p/p4pp1/2npN2Q/Pp6/1B1P4/1PP2PPP/RNB1R1K1 w kq - 0 13",
  "lado": "brancas",
  "dificuldade": 2,
  "pontos_base": 1000,
  "exigidos": 2,
  "solucao": {"Nxg6": {"hxg6": {"Qxh8": {}}}},
  "explicacao": "Mostrada só depois do acerto.",
  "ressalva": "Dúvidas históricas, mostradas depois do acerto.",
  "fonte": "Referência bibliográfica."
}
```

**Árvore de solução** (`solucao`), em SAN internacional (K, Q, R, B, N):

- Os níveis alternam: lance do visitante, resposta do adversário, lance do visitante…
- Num nível do visitante, **toda** chave é aceita como certa.
- Num nível do adversário, o servidor joga a **primeira** chave. As outras aparecem como
  variantes depois do acerto.
- `exigidos`: quantos lances o visitante precisa encontrar. O que vem depois é demonstração.
- `"tipo": "mate_em_2"` (opcional): exige que a árvore traga **todas** as defesas legais após
  a chave, cada uma com o mate. Veja o problema de Machado de Assis (1877).

Ao iniciar, o programa confere cada desafio com python-chess: FEN válida, lado que joga,
legalidade de cada lance, grafia canônica do SAN (`Rd8`, não `Rd8+`, se não for xeque), linha
com os lances exigidos e, nos mates em dois, todas as defesas. **Um desafio com erro fica
desativado** e o aviso aparece na janela do programa e em `instance/logs/erros.log`; os demais
continuam.

**Problema ainda não conferido:** use `"ativo": false`. Não cadastre posição, solução ou lance
que não tenha sido verificado no projeto da exposição.

## Origem dos dados atuais

Os seis desafios vêm do projeto da exposição (`Impressões de Xadrez`, arquivos
`estacoes/*.json` e `einstein_oppenheimer.json`). As FENs foram reconstruídas dos PGNs com
python-chess e conferem com as de referência. Pendências herdadas da exposição, já indicadas
nas ressalvas mostradas ao visitante:

- Análise com Stockfish ainda não feita em nenhuma estação.
- Problema de 1877: posição ainda a comparar com o diagrama original da Ilustração Brasileira.
- Napoleão × Bertrand: partida considerada fictícia. Einstein × Oppenheimer: atribuição
  contestada. Che × Ortega: notação não reproduzida pelas fontes consultadas.
- Turochamp × Glennie: notação da ChessBase (2017), legal do início ao fim; difere do texto
  datilografado de Turing no lance 21.
