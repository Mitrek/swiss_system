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
exec .venv/bin/python run.py "$@"
