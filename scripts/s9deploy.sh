#!/bin/bash
# Staging (only after Ahmed approves), after a backup: update wahy_signup to 20.0.1.3.5 (both times on staff screens) and install wahy_signup_meetings
# number in the sign-up settings). Nothing is sent.
#   sudo bash /tmp/sgsrc/scripts/s6deploy.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
ROOT=/var/backups/wahy-staging-deploy
B=$ROOT/bothtimes-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }
echo "== 0. checking that staging still has the files this builds on"
while read sum path; do
  [ "$(md5sum "$ADD/$path" | cut -c1-32)" = "$sum" ] || { echo "!! changed on the server: $path, nothing was done"; exit 1; }
done < $SRC/base9.md5
login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}
[ "$(Q "select latest_version from ir_module_module where name='wahy_signup'")" = "20.0.1.3.4" ] || { echo "!! wahy_signup is not at 20.0.1.3.4, nothing was done"; exit 1; }
grep -q '"version": "20.0.1.3.5"' $SRC/addons/wahy_signup/__manifest__.py
[ ! -e $ADD/wahy_signup_meetings ] || { echo "!! wahy_signup_meetings is already on the server, nothing was done"; exit 1; }
install -d -m 700 "$B"
rm -rf /tmp/wahy_signup.prev; cp -a $ADD/wahy_signup /tmp/wahy_signup.prev
echo "== 1. stopping Odoo and backing up to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
cp -a /tmp/wahy_signup.prev "$B/wahy_signup-before"
ln -sfn "$B" $ROOT/bothtimes-last
rollback() {
  set +e
  echo "!! FAILED: putting the database and wahy_signup back from $B"
  rm -rf $ADD/wahy_signup; cp -a /tmp/wahy_signup.prev $ADD/wahy_signup
  rm -rf $ADD/wahy_signup_meetings
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose start odoo
  login_ok && echo "== ROLLED BACK" || echo "!! rollback finished but the login page does not answer"
  exit 1
}
trap rollback ERR
echo "== 2. putting wahy_signup in place and updating it"
rm -rf $ADD/wahy_signup; cp -a $SRC/addons/wahy_signup $ADD/wahy_signup
chown -R --reference=/tmp/wahy_signup.prev $ADD/wahy_signup
cp -a $SRC/addons/wahy_signup_meetings $ADD/wahy_signup_meetings
chown -R --reference=/tmp/wahy_signup.prev $ADD/wahy_signup_meetings
find $ADD/wahy_signup $ADD/wahy_signup_meetings -name __pycache__ -prune -exec rm -rf {} +
docker compose run --rm -T --no-deps odoo odoo -d $DB -u wahy_signup -i wahy_signup_meetings --stop-after-init --no-http > "$B/install.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name in ('wahy_signup','wahy_signup_meetings')"
echo "== 3. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B"
