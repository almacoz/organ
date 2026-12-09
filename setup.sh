#!/usr/bin/env bash
# Organ: one-step setup (macOS / Linux).
#
#   ./setup.sh            # asks a few yes/no questions
#   ./setup.sh --yes      # accept every default (sync your browsers, register Claude Desktop, autostart bridge)
#   ./setup.sh --demo     # only the demo: no access to your real browser history
#
# What it does, in order:
#   1. finds Python 3.10+ and creates .venv (or reuses it), installs requirements
#   2. builds the demo graph and checks that Relate (embedded Neo4j) works
#   3. creates ./organ, a launcher that always uses .venv (no "source activate" needed)
#   4. optional: imports your Chrome/Brave/Edge history into ~/.browsergraph (local file, nothing uploaded)
#   5. optional: registers the MCP server in Claude Desktop / Cursor / Codex
#   6. optional (macOS): starts the extension bridge at login, so "Save & close" always works
#   7. prints where to load the Chrome extension
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
YES=0; DEMO=0; CLIENT=""
for a in "$@"; do
  case "$a" in
    --yes|-y) YES=1 ;;
    --demo) DEMO=1 ;;
    --client=*) CLIENT="${a#--client=}" ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "unknown option: $a (try --help)"; exit 2 ;;
  esac
done

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
ask()  {  # ask "question" default(Y|N) -> 0 for yes
  local def="$2" ans
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then [ "$def" = Y ]; return; fi
  read -r -p "  $1 [$([ "$def" = Y ] && echo Y/n || echo y/N)] " ans || true
  ans="${ans:-$def}"; [[ "$ans" =~ ^[YySs] ]]
}

bold "1/6  Python + virtualenv"
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || { echo "Python 3.10+ is required (https://www.python.org/downloads/)"; exit 1; }
ok "using $PY ($("$PY" -V 2>&1))"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
VPY="$ROOT/.venv/bin/python"
"$VPY" -m pip install -q --upgrade pip >/dev/null
"$VPY" -m pip install -q -r requirements.txt
ok "dependencies installed in .venv (relate-db, mcp)"

bold "2/6  Demo graph (checks that Relate works)"
"$VPY" cli.py demo --no-open >/dev/null
"$VPY" cli.py --db demo/demo.rl threads | head -1 | sed 's/^/  ✓ demo: /'

bold "3/6  ./organ launcher"
cat > organ <<EOF
#!/usr/bin/env bash
exec "$VPY" "$ROOT/cli.py" "\$@"
EOF
chmod +x organ
ok "./organ <command>  (same as python cli.py, always with .venv)"

bold "4/6  Your browser history"
SYNCED=0
if [ "$DEMO" = 1 ]; then
  warn "skipped (--demo). Run ./organ sync whenever you want."
elif ask "Import your Chrome/Brave/Edge history into a local graph (~/.browsergraph)? Nothing is uploaded." Y; then
  if ./organ sync; then SYNCED=1; ok "synced"; else warn "no browser history found; you can still use the demo"; fi
else
  warn "skipped. Run ./organ sync whenever you want."
fi

bold "5/6  Connect an agent (MCP)"
if [ -z "$CLIENT" ]; then
  if [ -d "$HOME/Library/Application Support/Claude" ] || [ -d "$HOME/.config/Claude" ]; then CLIENT=claude
  elif [ -d "$HOME/.cursor" ]; then CLIENT=cursor
  elif [ -d "$HOME/.codex" ]; then CLIENT=codex
  fi
fi
DBARG=()
[ "$SYNCED" = 1 ] || DBARG=(--db "$ROOT/demo/demo.rl")
if [ -n "$CLIENT" ] && [ "$CLIENT" != none ] && ask "Register Organ in $CLIENT$([ "$SYNCED" = 1 ] || echo ' (pointing at the demo graph)')?" Y; then
  ./organ ${DBARG[@]+"${DBARG[@]}"} install-mcp --client "$CLIENT" | sed 's/^/  /'
else
  warn "no agent registered. Later: ./organ install-mcp --client claude|cursor|codex"
fi
if command -v ollama >/dev/null 2>&1; then
  ok "Ollama found: ./organ chat  (100% offline agent)"
fi

bold "6/6  Browser extension bridge"
PLIST="$HOME/Library/LaunchAgents/dev.organ.bridge.plist"
if [ "$(uname)" = Darwin ] && ask "Start the bridge automatically at login (needed for 'Save & close all')?" Y; then
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.browsergraph"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>dev.organ.bridge</string>
  <key>ProgramArguments</key><array>
    <string>$VPY</string><string>$ROOT/cli.py</string>$([ "$SYNCED" = 1 ] || printf '<string>--db</string><string>%s</string>' "$ROOT/demo/demo.rl")
    <string>serve</string>$([ "$SYNCED" = 1 ] && printf '<string>--sync-every</string><string>15m</string>')
  </array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>$HOME/.browsergraph/bridge.log</string>
</dict></plist>
EOF
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load "$PLIST"
  ok "bridge running on 127.0.0.1:47811 (log: ~/.browsergraph/bridge.log; remove: launchctl unload $PLIST)"
else
  warn "start it when you use the extension:  ./organ serve --sync-every 15m"
fi

echo
bold "Done. Last step (30 s): load the extension"
echo "  chrome://extensions → Developer mode → Load unpacked → $ROOT/extension"
echo
echo "  See the demo:     ./organ demo"
echo "  Your threads:     ./organ threads"
echo "  Ask your agent:   «What did I leave pending? Which tabs are the same task?»"
