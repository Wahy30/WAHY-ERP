#!/bin/bash
# Staging: install the sign-up form (new wahy_signup 20.0.1.0.0, wahy_inbox_agents 20.0.1.11.0), after a backup.
# Mail sending is paused at the end (the mail queue job is switched off) so the checks send nothing; s1after.sh turns it back on.
#   sudo bash /tmp/sgsrc/scripts/s1deploy.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
B=/var/backups/wahy-staging-deploy/signup-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
echo "== 0. checking that staging still has the files this builds on"
while read sum path; do
  [ "$(md5sum "$ADD/$path" | cut -c1-32)" = "$sum" ] || { echo "!! changed on the server: $path, nothing was done"; exit 1; }
done < $SRC/base.md5
test ! -e $ADD/wahy_signup
grep -q '"version": "20.0.1.11.0"' $SRC/addons/wahy_inbox_agents/__manifest__.py
grep -q '"version": "20.0.1.0.0"' $SRC/addons/wahy_signup/__manifest__.py
install -d -m 700 "$B"
rm -rf /tmp/wahy_inbox_agents.prev; cp -a $ADD/wahy_inbox_agents /tmp/wahy_inbox_agents.prev
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }

login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}

echo "== 1. stopping Odoo and backing up the database to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
cp -a /tmp/wahy_inbox_agents.prev "$B/wahy_inbox_agents-before"
ls -la "$B"

rollback() {
  set +e
  echo "!! FAILED: putting the database and the module folders back from $B"
  rm -rf $ADD/wahy_inbox_agents; cp -a /tmp/wahy_inbox_agents.prev $ADD/wahy_inbox_agents
  rm -rf $ADD/wahy_signup
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose start odoo
  login_ok && echo "== ROLLED BACK" || echo "!! rollback finished but the login page does not answer"
  exit 1
}
trap rollback ERR

echo "== 2. putting the modules in place"
cp -a $SRC/addons/wahy_inbox_agents/. $ADD/wahy_inbox_agents/
cp -a $SRC/addons/wahy_signup $ADD/wahy_signup
chown -R --reference=/tmp/wahy_inbox_agents.prev $ADD/wahy_inbox_agents $ADD/wahy_signup
find $ADD/wahy_inbox_agents $ADD/wahy_signup -name __pycache__ -prune -exec rm -rf {} +

echo "== 3. upgrading"
docker compose run --rm -T --no-deps odoo odoo -d $DB -u wahy_inbox_agents -i wahy_signup --stop-after-init --no-http > "$B/upgrade.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/upgrade.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/upgrade.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name in ('wahy_inbox_agents','wahy_signup') order by name"

echo "== 4. pausing outgoing mail for the checks (mail queue job off)"
Q "update ir_cron set active=false where id=(select res_id from ir_model_data where module='mail' and name='ir_cron_mail_scheduler_action') returning id, active"
Q "select 'mails waiting before the checks: '||count(*) from mail_mail where state='outgoing'"

echo "== 5. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B. Outgoing mail is paused until s1after.sh runs."
