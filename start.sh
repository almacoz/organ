#!/usr/bin/env bash
# Organ: one command, no questions (macOS / Linux).
#
#   ./start.sh          # try it on the demo graph (safe: never reads your browser history)
#   ./start.sh --mine   # use your own Chrome / Brave / Edge history instead (stays on this computer)
#
# First run installs everything into .venv (~30 s). Then it opens the demo viewer and keeps the
# extension bridge running in this terminal. Stop it with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
MODE=demo
case "${1:-}" in
  --mine) MODE=mine ;;
  ""|--demo) ;;
  -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
  *) echo "unknown option: $1 (try --help)"; exit 2 ;;
esac

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import relate, mcp" 2>/dev/null; then
  PY=""
  for c in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      PY="$(command -v "$c")"; break
    fi
  done
  [ -n "$PY" ] || { echo "Organ needs Python 3.10 or newer: https://www.python.org/downloads/"; exit 1; }
  echo "▸ Installing Organ into .venv (first run only, ~30 s)…"
  "$PY" -m venv .venv
  .venv/bin/python -m pip install -q --upgrade pip >/dev/null
  .venv/bin/python -m pip install -q -r requirements.txt
fi
VPY="$ROOT/.venv/bin/python"

if [ "$MODE" = demo ]; then
  # Rebuild when missing or older than 12 h, so "2 days ago" in the demo is still 2 days ago.
  if [ ! -f demo/demo.rl ] || [ -z "$(find demo/demo.rl -mmin -720 2>/dev/null)" ]; then
    echo "▸ Building the demo graph…"
    "$VPY" cli.py demo --no-open >/dev/null
  fi
  DB=(--db "$ROOT/demo/demo.rl")
  SERVE=(serve)                          # demo: never sync the real history into the demo graph
  echo "▸ $("$VPY" cli.py "${DB[@]}" threads | head -1)"
else
  echo "▸ Reading your browser history (local copy, nothing is uploaded)…"
  "$VPY" cli.py sync
  DB=()
  SERVE=(serve --sync-every 15m)
fi

EXT="$ROOT/extension"
command -v pbcopy >/dev/null 2>&1 && printf '%s' "$EXT" | pbcopy && COPIED=" (path copied to clipboard)" || COPIED=""
cat <<EOF

  Organ is running. Leave this terminal open; Ctrl+C stops it.

  Dashboard:        http://127.0.0.1:47811/   (opens by itself; also a button in the extension)
  Extension, once:  chrome://extensions → Developer mode → Load unpacked → $EXT$COPIED
  Agent (optional): .venv/bin/python cli.py ${DB[*]+${DB[*]} }install-mcp --client claude   (then restart Claude Desktop)

EOF

URL="http://127.0.0.1:47811/"
if (exec 3<>/dev/tcp/127.0.0.1/47811) 2>/dev/null; then
  echo "  The bridge is already running on 127.0.0.1:47811 (another terminal or the login item)."
  "$VPY" -m webbrowser -t "$URL" >/dev/null 2>&1 || true
  exit 0
fi
( for _ in $(seq 1 40); do (exec 3<>/dev/tcp/127.0.0.1/47811) 2>/dev/null && break; sleep 0.5; done
  "$VPY" -m webbrowser -t "$URL" >/dev/null 2>&1 || true ) &
exec "$VPY" cli.py ${DB[@]+"${DB[@]}"} "${SERVE[@]}"
