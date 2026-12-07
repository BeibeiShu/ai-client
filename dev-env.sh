#!/usr/bin/env bash
# Load the dev environment: activate the venv and export variables from apps/api/.env.
# Usage (must be sourced, not executed):  source dev-env.sh

_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -f "$_root/apps/api/.venv/bin/activate" ]; then
  echo "dev-env: virtual environment not found at apps/api/.venv" >&2
  return 1
fi
source "$_root/apps/api/.venv/bin/activate"

if [ -f "$_root/apps/api/.env" ]; then
  set -a                      # export every variable defined while sourcing
  source "$_root/apps/api/.env"
  set +a
else
  echo "dev-env: apps/api/.env not found" >&2
  return 1
fi

if [ -z "${TEST_DATABASE_URL:-}" ]; then
  echo "dev-env: warning, TEST_DATABASE_URL is not set in apps/api/.env" >&2
fi

echo "dev-env: ready (venv active, variables loaded from apps/api/.env)"
unset _root
