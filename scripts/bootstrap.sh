#!/usr/bin/env bash
# Lumora Brain bootstrap: create the independent data volume, generate tokens,
# build the image, start the service on loopback and seed the initial goals.
#
# Idempotent: re-running never overwrites an existing deploy/.env or data.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${LUMORA_DATA_HOST_DIR:-/opt/lumora/data}"
ENV_FILE="$ROOT/deploy/.env"
BASE_URL="${LUMORA_BASE_URL:-http://127.0.0.1:8021}"

umask 077
mkdir -p "$DATA_DIR"/{data,backups,logs,apns}

if [ ! -f "$ENV_FILE" ]; then
  cp "$ROOT/deploy/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  python3 - "$ENV_FILE" <<'PY'
import secrets
import sys
from pathlib import Path

path = Path(sys.argv[1])
tokens = {
    "LUMORA_READ_TOKEN": secrets.token_hex(32),
    "LUMORA_WRITE_TOKEN": secrets.token_hex(32),
}
lines = []
for line in path.read_text(encoding="utf-8").splitlines():
    key = line.split("=", 1)[0].strip()
    if key in tokens:
        line = f"{key}={tokens[key]}"
    lines.append(line)
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
  echo "generated $ENV_FILE (mode 600) with fresh read/write tokens"
else
  chmod 600 "$ENV_FILE"
  echo "keeping existing $ENV_FILE"
fi

cd "$ROOT/deploy"
docker compose build
docker compose up -d

echo "waiting for health ..."
for _ in $(seq 1 60); do
  if curl -fsS "$BASE_URL/healthz" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if ! curl -fsS "$BASE_URL/healthz" >/dev/null 2>&1; then
  echo "service did not become healthy; check: docker compose logs brain" >&2
  exit 1
fi

# Initial goals are intentionally NOT created here. The three goals from the
# plan are user-confirmation seeds: create them manually once the user agrees:
#   docker compose exec -T brain python -m app.cli seed-goals

echo
echo "Lumora Brain is running"
echo "  API base (loopback): $BASE_URL"
echo "  MCP endpoint       : $BASE_URL/mcp            (read+write)"
echo "  MCP endpoint       : $BASE_URL/mcp-read       (read only)"
echo "  Tokens             : $ENV_FILE (never commit, never share)"
echo "  Data volume        : $DATA_DIR"
echo "  Public HTTPS       : not enabled; see deploy/nginx/lumora-brain.conf.draft"
