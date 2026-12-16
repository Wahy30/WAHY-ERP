#!/bin/bash
# Staging (only after Ahmed approves), after a backup: update wahy_signup to 20.0.1.3.0 (trial length, minimum
# notice, how far ahead the form looks and how many times it shows move from the code to Wahy settings, with the old
# numbers as defaults), wahy_links to 20.0.1.1.0 (the chat top bar fits at 100% zoom) and wahy_hr_links to 20.0.1.1.0
# (the teacher screen opens for staff without HR rights). Nothing is sent.
#   sudo bash /tmp/sgsrc/scripts/s4deploy.sh
set -euo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADD=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
DB=wahy_staging
ROOT=/var/backups/wahy-staging-deploy
B=$ROOT/trialsettings-$(date -u +%Y%m%d-%H%M%S)
cd $STAGING
Q() { docker compose exec -T db psql -U odoo -d $DB -Atc "$1"; }
echo "== 0. checking that staging still has the files this builds on"
while read sum path; do
  [ "$(md5sum "$ADD/$path" | cut -c1-32)" = "$sum" ] || { echo "!! changed on the server: $path, nothing was done"; exit 1; }
done < $SRC/base4.md5
login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}
[ "$(Q "select latest_version from ir_module_module where name='wahy_signup'")" = "20.0.1.2.0" ] || { echo "!! wahy_signup is not at 20.0.1.2.0, nothing was done"; exit 1; }
grep -q '"version": "20.0.1.3.0"' $SRC/addons/wahy_signup/__manifest__.py
grep -q '"version": "20.0.1.1.0"' $SRC/addons/wahy_links/__manifest__.py
grep -q '"version": "20.0.1.1.0"' $SRC/addons/wahy_hr_links/__manifest__.py
install -d -m 700 "$B"
rm -rf /tmp/wahy_signup.prev /tmp/wahy_links.prev; cp -a $ADD/wahy_signup /tmp/wahy_signup.prev; cp -a $ADD/wahy_links /tmp/wahy_links.prev; rm -rf /tmp/wahy_hr_links.prev; cp -a $ADD/wahy_hr_links /tmp/wahy_hr_links.prev
echo "== 1. stopping Odoo and backing up to $B"
docker compose stop odoo
trap 'echo "!! backup failed; starting Odoo again, nothing changed"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
test -s "$B/database.dump"
cp -a /tmp/wahy_signup.prev "$B/wahy_signup-before"; cp -a /tmp/wahy_links.prev "$B/wahy_links-before"; cp -a /tmp/wahy_hr_links.prev "$B/wahy_hr_links-before"
ln -sfn "$B" $ROOT/trialsettings-last
rollback() {
  set +e
  echo "!! FAILED: putting the database, wahy_signup and wahy_links back from $B"
  rm -rf $ADD/wahy_links; cp -a /tmp/wahy_links.prev $ADD/wahy_links
  rm -rf $ADD/wahy_hr_links; cp -a /tmp/wahy_hr_links.prev $ADD/wahy_hr_links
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
echo "== 2. putting wahy_signup and wahy_links in place and updating them"
rm -rf $ADD/wahy_signup; cp -a $SRC/addons/wahy_signup $ADD/wahy_signup
rm -rf $ADD/wahy_links; cp -a $SRC/addons/wahy_links $ADD/wahy_links
rm -rf $ADD/wahy_hr_links; cp -a $SRC/addons/wahy_hr_links $ADD/wahy_hr_links
chown -R --reference=/tmp/wahy_signup.prev $ADD/wahy_signup $ADD/wahy_links $ADD/wahy_hr_links
find $ADD/wahy_signup $ADD/wahy_links $ADD/wahy_hr_links -name __pycache__ -prune -exec rm -rf {} +
docker compose run --rm -T --no-deps odoo odoo -d $DB -u wahy_signup,wahy_links,wahy_hr_links --stop-after-init --no-http > "$B/install.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi
Q "select name, latest_version, state from ir_module_module where name in ('wahy_signup','wahy_links','wahy_hr_links') order by name"
echo "== 3. starting Odoo"
docker compose start odoo
login_ok || false
trap - ERR
echo "== DONE. Backup: $B"
