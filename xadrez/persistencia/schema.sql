CREATE TABLE config (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE jogador (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    nome     TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(trim(nome)) > 0),
    rating   INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 4000),
    situacao TEXT NOT NULL DEFAULT 'ativo'
             CHECK (situacao IN ('ativo', 'inativo', 'desistente'))
);

CREATE TABLE rodada (
    numero          INTEGER PRIMARY KEY CHECK (numero >= 1),
    folga           INTEGER REFERENCES jogador(id),
    arbitro         INTEGER REFERENCES jogador(id),
    substituto      INTEGER REFERENCES jogador(id),
    origem          TEXT NOT NULL DEFAULT '',
    situacao_solver TEXT NOT NULL DEFAULT '',
    criada_em       TEXT NOT NULL
);

CREATE TABLE partida (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    rodada    INTEGER NOT NULL REFERENCES rodada(numero) ON DELETE CASCADE,
    mesa      INTEGER NOT NULL CHECK (mesa >= 1),
    brancas   INTEGER NOT NULL REFERENCES jogador(id),
    pretas    INTEGER NOT NULL REFERENCES jogador(id),
    resultado TEXT CHECK (resultado IN ('1-0','1/2','0-1','WO-B','WO-P','WO-D')),
    revisao   INTEGER NOT NULL DEFAULT 0,
    CHECK (brancas <> pretas),
    UNIQUE (rodada, mesa),
    UNIQUE (rodada, brancas),
    UNIQUE (rodada, pretas)
);

-- Plano de contingência vigente: uma linha por rodada futura.
CREATE TABLE plano (
    numero INTEGER PRIMARY KEY,
    folga  INTEGER,
    mesas  TEXT NOT NULL          -- JSON [[a, b], ...]
);

-- Prévia da próxima rodada, à espera de confirmação (no máximo uma).
CREATE TABLE previa (
    id     INTEGER PRIMARY KEY CHECK (id = 1),
    versao INTEGER NOT NULL,      -- versão do torneio em que foi calculada
    dados  TEXT NOT NULL
);

CREATE TABLE repeticao_autorizada (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    a  INTEGER NOT NULL REFERENCES jogador(id),
    b  INTEGER NOT NULL REFERENCES jogador(id)
);

CREATE TABLE auditoria (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    quando   TEXT NOT NULL,
    acao     TEXT NOT NULL,
    detalhes TEXT NOT NULL DEFAULT '{}'
);
