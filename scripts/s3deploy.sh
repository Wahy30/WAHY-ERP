#!/bin/bash
# Staging (only after Ahmed approves): install wahy_links 20.0.1.0.0, after a backup. It adds buttons and the lesson's
# subject only; it sends nothing.
#   sudo bash /tmp/sgsrc/scripts/s3deploy.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
ROOT=/var/backups/wahy-staging-deploy
B=$ROOT/links-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }
echo "== 0. checking that staging still has the files this builds on"
while read sum path; do
  [ "$(md5sum "$ADD/$path" | cut -c1-32)" = "$sum" ] || { echo "!! changed on the server: $path, nothing was done"; exit 1; }
done < $SRC/base3.md5
test ! -e $ADD/wahy_links || { echo "!! wahy_links already exists, nothing was done"; exit 1; }
login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}
install -d -m 700 "$B"
echo "== 1. stopping Odoo and backing up to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
ln -sfn "$B" $ROOT/links-last
rollback() {
  set +e
  echo "!! FAILED: putting the database back from $B and removing wahy_links"
  rm -rf $ADD/wahy_links
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose start odoo
  login_ok && echo "== ROLLED BACK" || echo "!! rollback finished but the login page does not answer"
  exit 1
}
trap rollback ERR
echo "== 2. putting the module in place and installing"
cp -a $SRC/addons/wahy_links $ADD/wahy_links
chown -R --reference=$ADD/wahy_signup $ADD/wahy_links
find $ADD/wahy_links -name __pycache__ -prune -exec rm -rf {} +
docker compose run --rm -T --no-deps odoo odoo -d $DB -i wahy_links --stop-after-init --no-http > "$B/install.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name='wahy_links'"
Q "select 'lessons with a subject: ' || count(subject_id) || ' of ' || count(*) from wahy_session"
echo "== 3. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B"
