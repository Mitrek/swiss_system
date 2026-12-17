#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    echo "Preparando a primeira execução (precisa de internet apenas desta vez)..."
    python3 -m venv .venv
    if ! .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt; then
        rm -rf .venv
        echo "Falha ao instalar as dependências." >&2
        exit 1
    fi
fi
# instalações anteriores ao museu interativo: instala o que faltar, sem impedir o torneio
if ! .venv/bin/python -c "import flask, waitress, chess" 2>/dev/null; then
    echo "Instalando componentes novos (museu interativo). Precisa de internet..."
    .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt \
        || echo "Sem internet agora: o museu interativo fica indisponível; o torneio funciona normalmente."
fi
exec .venv/bin/python run.py "$@"
