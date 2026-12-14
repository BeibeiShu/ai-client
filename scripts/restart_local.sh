#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

(cd apps/web && npm run build)
if systemctl --user is-active --quiet ai-client-local-api.service &&
  systemctl --user is-active --quiet ai-client-local-https.service; then
  systemctl --user restart ai-client-local-api.service ai-client-local-https.service
else
  systemctl --user stop aiclient-local-api.service
  systemd-run --user --unit=aiclient-local-api.service --collect \
    --working-directory="$PWD/apps/api" \
    "$PWD/apps/api/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000
  systemctl --user restart aiclient-local-web.service
fi
curl -fsS --retry 12 --retry-connrefused --retry-delay 1 http://127.0.0.1:8000/health
printf '\n'
