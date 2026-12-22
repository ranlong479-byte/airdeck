#!/usr/bin/env bash
# Launch AirDeck.app + built-in Tailscale remote PWA server and open the Mac pairing console.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${AIRDECK_PORT:-8767}"
HOSTNAME_TS="${AIRDECK_TS_HOSTNAME:-airdeck-mac}"

if [[ -d "$ROOT/app/build/AirDeck.app" ]]; then
  open "$ROOT/app/build/AirDeck.app"
elif [[ -d "/Applications/AirDeck.app" ]]; then
  open "/Applications/AirDeck.app"
fi

# Open the loopback Mac pairing console after the server binds.
(sleep 1.5 && open "http://127.0.0.1:${PORT}/setup" 2>/dev/null || true) &

exec "$ROOT/.venv/bin/airdeck" remote --tailscale --lan --port "$PORT" --ts-hostname "$HOSTNAME_TS" "$@"
