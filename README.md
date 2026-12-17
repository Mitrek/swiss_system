# Gerenciador de Torneios de Xadrez – Sistema Suíço

Aplicação para torneios presenciais. Funciona **sem internet** depois da primeira
execução e pode ser usada por vários aparelhos na mesma rede.

## Iniciar

Requer [Python](https://www.python.org/downloads/) 3.13 ou 3.14.

- **Windows:** dois cliques em `iniciar.bat`
- **Linux:** `./iniciar.sh`

A primeira execução instala as dependências e **precisa de internet**. Faça isso antes do
dia do torneio. O navegador abre em `http://localhost:8000/admin` e pede a criação de uma
senha administrativa.

| Endereço | O que é | Senha |
|---|---|---|
| `/` | Telão: confrontos, classificação, árbitro | não |
| `/admin` | Administração | sim |
| `/demo/admin` | Demonstração, com dados fictícios e separados | sim |
| `/museu/` | Museu interativo (Chess Arcade) para os visitantes | não |

Opções: `--porta 8001`, `--sem-navegador`, `--dados PASTA`.

## Acesso por outros aparelhos

1. Conecte todos à mesma rede. A janela do programa mostra o endereço, como
   `http://192.168.0.10:8000/`.
2. No primeiro uso o Windows pergunta sobre o firewall: permita em **redes privadas**.
   Se a pergunta não apareceu, abra o PowerShell como administrador e execute:
   ```powershell
   New-NetFirewallRule -DisplayName "Torneio de Xadrez" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   ```
3. Redes de convidados e algumas redes institucionais impedem a comunicação entre aparelhos.
   Nesse caso, use o roteador de um celular ou um cabo HDMI para o telão.

## Antes do torneio

- [ ] Abrir o programa uma vez **com internet**, no computador que será usado
- [ ] Testar o telão e um celular na rede do local
- [ ] Abrir `/museu/` num celular e jogar uma partida até o fim
- [ ] Jogar a demonstração inteira
- [ ] Cadastrar os participantes (ou importar CSV: `nome;rating`)
- [ ] Desativar a suspensão e as atualizações automáticas do Windows; manter na tomada
- [ ] Levar um pendrive para os backups

## Durante o torneio

1. **Rodada → Gerar prévia → Confirmar e publicar.** Só então ela aparece no telão.
2. Um clique em `1–0`, `½–½` ou `0–1` lança o resultado. Ausências ficam no botão `W.O.`.
3. Com todos os resultados lançados, gere a prévia da próxima rodada.

**Rever rodadas no telão:** setas ‹ ›, clique na barra de progresso, teclas ← → ou deslize no
celular. `Esc` volta à rodada atual; sem isso, o telão volta sozinho em 2 minutos.

| Situação | O que fazer |
|---|---|
| Resultado errado | Clique no resultado certo. Se for de rodada anterior, use Histórico; o sistema pergunta se mantém ou refaz os confrontos seguintes. |
| Alguém desistiu | Participantes → Editar → Registrar desistência |
| Alguém chegou atrasado | Cadastre normalmente; entra na próxima rodada com 0 ponto |
| Os dois faltaram | W.O. → W.O. duplo |
| Computador travou ou desligou | Abra o programa de novo: tudo continua de onde parou |
| O sistema diz que é inviável | Ele mostra as alternativas. Nada muda sem sua autorização. |
| Pouco tempo | Configurações → reduza o número de rodadas |
| Esqueceu a senha | Feche o programa e execute `.venv\Scripts\python run.py --redefinir-senha` |

## Dados e backups

Cada torneio é um arquivo em `instance/torneios/`. Há backup automático ao publicar e ao
concluir cada rodada, em `instance/torneios/backups/`. Em Configurações é possível baixar,
restaurar e exportar (CSV e JSON).

**Computador reserva:** instale o programa nele, baixe o último backup e importe-o em
Configurações.

## Testes

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest                                  # suíte completa, ~1,5 min
.venv\Scripts\python -m xadrez.simulador --modo rapido          # 200 torneios
.venv\Scripts\python -m xadrez.simulador --modo intensivo       # 10.000 torneios, ~5 min
.venv\Scripts\python -m xadrez.simulador --reproduzir 100042    # repete uma simulação
```

Os relatórios ficam em `relatorios/`, com a semente de cada falha.

## Documentação

- [docs/ALGORITMO.md](docs/ALGORITMO.md): emparceiramento, garantias e desempates
- [docs/ARQUITETURA.md](docs/ARQUITETURA.md): organização do código e decisões
- [docs/MUSEU.md](docs/MUSEU.md): museu interativo, pontuação e cadastro de desafios
- [AGENTS.md](AGENTS.md): regras para quem for alterar o projeto
