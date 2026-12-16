#!/bin/bash
# Staging: update wahy_signup 20.0.1.0.0 -> 20.0.1.0.1 (form script served on its own, outside the minified bundle), after a backup.
# Outgoing mail stays paused for the checks.
#   sudo bash /tmp/sgsrc/scripts/s1update.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
B=/var/backups/wahy-staging-deploy/signup-fix-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }
[ "$(Q "select latest_version from ir_module_module where name='wahy_signup'")" = "20.0.1.0.0" ] || { echo "!! wahy_signup is not at 20.0.1.0.0, nothing was done"; exit 1; }
grep -q '"version": "20.0.1.0.1"' $SRC/addons/wahy_signup/__manifest__.py
install -d -m 700 "$B"
rm -rf /tmp/wahy_signup.prev; cp -a $ADD/wahy_signup /tmp/wahy_signup.prev
login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}
echo "== 1. stopping Odoo and backing up to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
cp -a /tmp/wahy_signup.prev "$B/wahy_signup-before"
rollback() {
  set +e
  echo "!! FAILED: putting the database and the module folder back from $B"
  rm -rf $ADD/wahy_signup; cp -a /tmp/wahy_signup.prev $ADD/wahy_signup
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose start odoo
  login_ok && echo "== ROLLED BACK" || echo "!! rollback finished but the login page does not answer"
  exit 1
}
trap rollback ERR
echo "== 2. putting the module in place and upgrading"
rm -rf $ADD/wahy_signup; cp -a $SRC/addons/wahy_signup $ADD/wahy_signup
chown -R --reference=/tmp/wahy_signup.prev $ADD/wahy_signup
find $ADD/wahy_signup -name __pycache__ -prune -exec rm -rf {} +
docker compose run --rm -T --no-deps odoo odoo -d $DB -u wahy_signup --stop-after-init --no-http > "$B/upgrade.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/upgrade.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/upgrade.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name='wahy_signup'"
echo "mail queue job active: $(Q "select active from ir_cron where id=(select res_id from ir_model_data where module='mail' and name='ir_cron_mail_scheduler_action')")"
echo "== 3. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B"
