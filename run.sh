#!/usr/bin/env bash
# One command: install, make safe passwords on the first run, start the server.   ./run.sh
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
[ -d .venv ] || "$PY" -m venv .venv
. .venv/bin/activate
[ "${TT_SKIP_PIP:-0}" = "1" ] || pip install -q -r requirements.txt
python -m app.makeenv
CALLER_PORT="${PORT:-}"            # a PORT given on the command line or by the host wins over the one in .env
# .env fills in only what the environment does not already have (Codespaces secrets and exported variables win)
if [ -f .env ]; then
  while IFS='=' read -r k v; do
    case "$k" in ""|\#*) continue ;; esac
    [ -n "${!k:-}" ] || export "$k=$v"
  done < .env
fi
[ -z "$CALLER_PORT" ] || PORT="$CALLER_PORT"
export TT_REQUIRE_SECURE=1
echo "เปิดที่ http://localhost:${PORT:-8000}  (หยุดด้วย Ctrl+C)"
exec uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}"   # HOST=127.0.0.1 when a front server (Caddy / nginx) on the same machine is the only way in
