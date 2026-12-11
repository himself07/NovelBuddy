#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -r requirements.txt
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8788}"
exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT" "$@"
