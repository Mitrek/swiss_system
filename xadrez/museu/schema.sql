-- Banco do museu (instance/museu.db). Independente dos torneios.
-- Tempos em milissegundos do relógio do servidor.

CREATE TABLE IF NOT EXISTS sessao (
    id             TEXT PRIMARY KEY,                 -- token aleatório
    apelido        TEXT NOT NULL CHECK (length(apelido) BETWEEN 1 AND 16),
    desafios       TEXT NOT NULL,                    -- JSON: ids na ordem das fases
    criada_ms      INTEGER NOT NULL,
    fase           INTEGER NOT NULL DEFAULT 0,       -- índice em `desafios`
    lances         TEXT NOT NULL DEFAULT '[]',       -- JSON: SAN já jogados na fase
    situacao       TEXT NOT NULL DEFAULT 'jogando'
                   CHECK (situacao IN ('jogando', 'resolvido', 'concluida')),
    fase_inicio_ms INTEGER NOT NULL,
    fase_erros     INTEGER NOT NULL DEFAULT 0,
    pontos         INTEGER NOT NULL DEFAULT 0 CHECK (pontos >= 0),
    resolvidos     INTEGER NOT NULL DEFAULT 0,
    erros          INTEGER NOT NULL DEFAULT 0,
    tempo_ms       INTEGER NOT NULL DEFAULT 0,       -- soma das fases encerradas
    historico      TEXT NOT NULL DEFAULT '',         -- A acerto, E erro, P pulou
    ultimo_ms      INTEGER NOT NULL,
    concluida_ms   INTEGER
);

CREATE INDEX IF NOT EXISTS sessao_ranking
    ON sessao (pontos DESC, tempo_ms, resolvidos DESC, concluida_ms)
    WHERE concluida_ms IS NOT NULL;

CREATE TABLE IF NOT EXISTS etapa (
    sessao    TEXT NOT NULL REFERENCES sessao (id) ON DELETE CASCADE,
    ordem     INTEGER NOT NULL,
    desafio   TEXT NOT NULL,
    situacao  TEXT NOT NULL CHECK (situacao IN ('resolvido', 'pulado')),
    pontos    INTEGER NOT NULL,
    bonus     INTEGER NOT NULL,
    erros     INTEGER NOT NULL,
    tempo_ms  INTEGER NOT NULL,
    PRIMARY KEY (sessao, ordem)
);
