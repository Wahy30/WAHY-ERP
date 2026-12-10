#!/usr/bin/env bash
# Run on the authorized staging host BEFORE starting any public service.
# Read-only checks; never prints secrets or changes DNS.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
[[ "${COMPOSE_PROJECT_NAME:-wahy-staging}" == wahy-staging ]]
[[ -f .env && ! -L .env && "$(stat -c '%a' .env)" == 600 ]]
[[ -d private && ! -L private && "$(stat -c '%a' private)" == 700 ]]
[[ -f private/odoo.conf && ! -L private/odoo.conf ]]
command -v docker >/dev/null
command -v python3 >/dev/null
command -v age >/dev/null
command -v flock >/dev/null
docker compose config -q
docker compose config --format json | python3 preflight_checks.py
echo "Local config checks passed; separate host security, DNS, TLS, backup destination and owner approval still required."
