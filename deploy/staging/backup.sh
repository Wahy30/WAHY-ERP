#!/usr/bin/env bash
# Staging-only operational snapshot. Run during an approved maintenance window.
set -euo pipefail
umask 077
if [[ $# != 2 ]]; then
  echo "Usage: $0 /absolute/new-backup.age age1PUBLICRECIPIENT" >&2
  exit 2
fi
output="$1"
recipient="$2"
[[ "$output" == /*.age && "$recipient" == age1* ]]
[[ ! -e "$output" && ! -L "$output" ]]
: "${WAHY_BACKUP_WORKDIR:?Set a private temporary directory on encrypted storage}"
[[ "$WAHY_BACKUP_WORKDIR" == /* && -d "$WAHY_BACKUP_WORKDIR" && ! -L "$WAHY_BACKUP_WORKDIR" ]]
[[ "$(stat -c '%a' "$WAHY_BACKUP_WORKDIR")" == 700 ]]
command -v age >/dev/null
command -v flock >/dev/null
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
project="${COMPOSE_PROJECT_NAME:-wahy-staging}"
case "$project" in
  wahy-staging) ;;
  wahy-staging-ci) [[ "${CI:-}" == true ]] ;;
  *) echo "Refusing non-staging project" >&2; exit 1 ;;
esac
export COMPOSE_PROJECT_NAME="$project"
mkdir -p private
exec 9>private/backup.lock
flock -n 9 || { echo "Backup already running" >&2; exit 1; }
# No concurrent upgrade, shell, integration or direct database writes may occur.
# The host operator must enforce that maintenance condition.
docker compose ps --status running --services | grep -Fx db >/dev/null
docker compose ps --status running --services | grep -Fx odoo >/dev/null
snapshot="$(mktemp -d "$WAHY_BACKUP_WORKDIR/snapshot.XXXXXXXX")"
resume=0
cleanup() {
  rc=$?
  trap - EXIT
  if [[ "$resume" == 1 ]]; then
    if ! docker compose start odoo; then
      echo "Odoo restart failed; operator action required" >&2
      rc=1
    fi
  fi
  rm -rf -- "$snapshot"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
resume=1
docker compose stop odoo
docker compose exec -T db pg_dump -U odoo -Fc wahy_staging > "$snapshot/database.dump"
docker compose run --rm -T --no-deps odoo tar -C /var/lib/odoo/filestore/wahy_staging -cf - . > "$snapshot/filestore.tar"
(cd "$snapshot" && sha256sum database.dump filestore.tar > SHA256SUMS)
# Snapshot is complete; release web downtime before encryption.
docker compose start odoo
resume=0
bash ../../scripts/encrypt_backup.sh "$snapshot" "$output" "$recipient"
echo "WAHY_STAGING_BACKUP_CREATED"
