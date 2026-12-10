#!/usr/bin/env bash
# CI-only: actual Caddy HTTPS on localhost, using a disposable internal CA.
set -euo pipefail
[[ "${CI:-}" == true && "${COMPOSE_PROJECT_NAME:-}" == wahy-staging-ci && "$STAGING_HOST" == localhost ]]
docker compose config -q
docker compose up -d
umask 077
for attempt in $(seq 1 90); do
  if docker compose exec -T proxy cat /data/caddy/pki/authorities/local/root.crt > private/ci-root.crt 2>/dev/null &&
     curl --silent --show-error --fail --cacert private/ci-root.crt --user "$STAGING_GATE_USER:$STAGING_GATE_PASSWORD" https://localhost/web/login?db=wahy_staging -o /dev/null; then
    break
  fi
  if [[ "$attempt" == 90 ]]; then
    echo "Staging TLS/login readiness failed" >&2
    docker compose ps
    docker compose logs --tail=70 odoo proxy
    exit 1
  fi
  sleep 2
done
for path in /web/login /odoo /web/manifest.webmanifest; do
  code="$(curl -sS --cacert private/ci-root.crt -o /dev/null -w '%{http_code}' "https://localhost$path")"
  [[ "$code" == 401 ]]
done
for path in /web/database/manager /web/database/list /web/database/backup; do
  code="$(curl -sS --cacert private/ci-root.crt --user "$STAGING_GATE_USER:$STAGING_GATE_PASSWORD" -o /dev/null -w '%{http_code}' "https://localhost$path")"
  [[ "$code" == 404 ]]
done
curl -fsS --cacert private/ci-root.crt --user "$STAGING_GATE_USER:$STAGING_GATE_PASSWORD" 'https://localhost/web/login?db=wahy_staging' -o private/ci-login.html
grep -q 'wahy_core/static/img/wahy-logo.png' private/ci-login.html
# The database and Odoo must have no published ports.
for svc in db odoo; do
  docker inspect "$(docker compose ps -q "$svc")" --format '{{json .HostConfig.PortBindings}}' | python3 -c 'import sys,json; assert not json.load(sys.stdin)'
done
echo "WAHY_STAGING_TLS_GATE_OK"
