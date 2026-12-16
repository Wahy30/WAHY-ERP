#!/bin/bash
# Staging (only after Ahmed approves): wahy_signup 20.0.1.0.1 -> 20.0.1.1.0 and new wahy_geo 20.0.1.0.0, after a backup.
# Before the checks, the script notes the last mail id and whether the mail queue job was on, then pauses the job,
# so the checks send nothing. s2after.sh cancels only the test mails made after that id and puts the job back as it was.
#   sudo bash /tmp/sgsrc/scripts/s2deploy.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
ROOT=/var/backups/wahy-staging-deploy
B=$ROOT/geo-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }
echo "== 0. checking that staging still has the files this builds on"
while read sum path; do
  [ "$(md5sum "$ADD/$path" | cut -c1-32)" = "$sum" ] || { echo "!! changed on the server: $path, nothing was done"; exit 1; }
done < $SRC/base.md5
test ! -e $ADD/wahy_geo
[ "$(Q "select latest_version from ir_module_module where name='wahy_signup'")" = "20.0.1.0.1" ] || { echo "!! wahy_signup is not at 20.0.1.0.1, nothing was done"; exit 1; }
grep -q '"version": "20.0.1.1.0"' $SRC/addons/wahy_signup/__manifest__.py
grep -q '"version": "20.0.1.0.0"' $SRC/addons/wahy_geo/__manifest__.py
install -d -m 700 "$B"
rm -rf /tmp/wahy_signup.prev; cp -a $ADD/wahy_signup /tmp/wahy_signup.prev
rm -rf /tmp/wahy_signup.prev/static/review
login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}
CRON="(select res_id from ir_model_data where module='mail' and name='ir_cron_mail_scheduler_action')"
echo "== 1. stopping Odoo and backing up to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
cp -a /tmp/wahy_signup.prev "$B/wahy_signup-before"
# What the mail queue looked like before, so s2after.sh can put it back exactly.
echo "LAST_MAIL_ID=$(Q "select coalesce(max(id),0) from mail_mail")" > "$B/mail.state"
echo "CRON_ACTIVE=$(Q "select active from ir_cron where id=$CRON")" >> "$B/mail.state"
cat "$B/mail.state"
ln -sfn "$B" $ROOT/geo-last
rollback() {
  set +e
  echo "!! FAILED: putting the database and the module folders back from $B"
  rm -rf $ADD/wahy_signup; cp -a /tmp/wahy_signup.prev $ADD/wahy_signup
  rm -rf $ADD/wahy_geo
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose start odoo
  login_ok && echo "== ROLLED BACK" || echo "!! rollback finished but the login page does not answer"
  exit 1
}
trap rollback ERR
echo "== 2. putting the modules in place and upgrading"
rm -rf $ADD/wahy_signup; cp -a $SRC/addons/wahy_signup $ADD/wahy_signup
cp -a $SRC/addons/wahy_geo $ADD/wahy_geo
chown -R --reference=/tmp/wahy_signup.prev $ADD/wahy_signup $ADD/wahy_geo
find $ADD/wahy_signup $ADD/wahy_geo -name __pycache__ -prune -exec rm -rf {} +
docker compose run --rm -T --no-deps odoo odoo -d $DB -i wahy_geo -u wahy_signup --stop-after-init --no-http > "$B/upgrade.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/upgrade.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/upgrade.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name in ('wahy_signup','wahy_geo') order by name"
Q "select 'state time zones: ' || count(*) from wahy_state_timezone"
echo "== 3. pausing outgoing mail for the checks"
Q "update ir_cron set active=false where id=$CRON returning id, active"
echo "== 4. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B. Outgoing mail is paused until s2after.sh runs."
