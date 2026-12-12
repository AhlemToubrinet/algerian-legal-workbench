#!/usr/bin/env bash
# Start the backend (API, port 8080) and the frontend (web interface, port 8000). Ctrl+C stops both.
#
#   bash scripts/start.sh
#
# Works from any folder, without activating the environment: it uses .venv's Python when it exists.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="$ROOT/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="python3"

"$PY" -m uvicorn api.main:app --port 8080 &
API=$!
"$PY" -m http.server 8000 --directory web >/dev/null 2>&1 &
WEB=$!
trap 'kill $API $WEB 2>/dev/null' EXIT INT TERM

echo "backend : http://localhost:8080 (the first request loads the models)"
echo "frontend: http://localhost:8000  <- open this one"
echo "Ctrl+C stops both."
wait
