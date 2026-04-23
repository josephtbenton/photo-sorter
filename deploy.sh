#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

if [ -f "$HERE/deploy.config" ]; then
  # shellcheck source=/dev/null
  source "$HERE/deploy.config"
fi

NAS_HOST="${NAS_HOST:-}"
NAS_USER="${NAS_USER:-}"
NAS_PATH="${NAS_PATH:-/volume1/docker/photo-sorter}"

if [ -z "$NAS_HOST" ] || [ -z "$NAS_USER" ]; then
  echo "error: NAS_HOST and NAS_USER must be set." >&2
  echo "copy deploy.config.example to deploy.config and fill in your values," >&2
  echo "or export NAS_HOST=... NAS_USER=... before running this script." >&2
  exit 1
fi

MODE="${1:-sync}"

echo "→ syncing $HERE → $NAS_USER@$NAS_HOST:$NAS_PATH"

ssh "$NAS_USER@$NAS_HOST" "mkdir -p $NAS_PATH"

tar -czf - \
  --exclude '.git' \
  --exclude '__pycache__' \
  --exclude '.DS_Store' \
  --exclude 'deploy.sh' \
  --exclude 'deploy.config' \
  --exclude 'deploy.config.example' \
  -C "$HERE" . \
  | ssh "$NAS_USER@$NAS_HOST" "cd $NAS_PATH && tar -xzf -"

echo "✓ synced"

case "$MODE" in
  restart)
    ssh -t "$NAS_USER@$NAS_HOST" "cd $NAS_PATH && sudo /usr/local/bin/docker compose restart photo-sorter"
    echo "✓ container restarted (use this when only static/ or server.py changed)"
    ;;
  rebuild)
    ssh -t "$NAS_USER@$NAS_HOST" "cd $NAS_PATH && sudo /usr/local/bin/docker compose down && sudo /usr/local/bin/docker compose build --no-cache && sudo /usr/local/bin/docker compose up -d"
    echo "✓ container rebuilt"
    ;;
  sync)
    echo "(sync only — pass 'restart' or 'rebuild' as arg to also update the container)"
    ;;
  *)
    echo "usage: $0 [sync|restart|rebuild]" >&2
    exit 1
    ;;
esac
