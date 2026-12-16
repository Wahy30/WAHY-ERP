#!/bin/bash
# Sign-up form: install and test on a COPY of the staging database. Staging itself is not touched.
# Real sending is off in the copy (WhatsApp sending and inbox automation switched off, mail servers disabled).
#   sudo bash /tmp/sgsrc/scripts/s1copy.sh
set -uo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADDONS=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
W=/tmp/s1copy
COPY=wahy_s1check
cd $STAGING
echo "== 0. checking that staging still has the files this builds on"
BAD=0
while read sum path; do
  have=$(md5sum "$ADDONS/$path" 2>/dev/null | cut -c1-32)
  [ "$have" = "$sum" ] || { echo "!! changed on the server: $path"; BAD=1; }
done < $SRC/base.md5
[ -e $ADDONS/wahy_signup ] && { echo "!! wahy_signup already exists on the server"; BAD=1; }
[ $BAD = 0 ] || { echo "!! STOPPED: something changed on the server, nothing was done"; exit 1; }
Q() { docker compose exec -T db psql -U odoo -d "$1" -Atc "$2"; }
echo "website module on staging: $(Q wahy_staging "select coalesce((select state from ir_module_module where name='website'),'not found')")"
rm -rf $W; mkdir -p $W/addons
cp -a $ADDONS/wahy_inbox_agents $W/addons/
cp -a $SRC/addons/. $W/addons/
grep -h '"version"' $W/addons/wahy_inbox_agents/__manifest__.py $W/addons/wahy_signup/__manifest__.py
CONF=$(docker compose exec -T odoo sh -c 'cat "${ODOO_RC:-/etc/odoo/odoo.conf}"')
AP=$(echo "$CONF" | grep -E '^\s*addons_path' | head -1 | cut -d= -f2 | tr -d ' \r')
ODOO="docker compose run --rm -T --no-deps -e WAHY_META_SEND_ENABLED=0 -e WAHY_INBOX_AUTOMATION=0 -v $W/addons:/mnt/s1:ro odoo odoo"
OPTS="-d $COPY --db-filter=^wahy_s1check$ --addons-path=/mnt/s1,$AP --http-port=8099 --max-cron-threads=0"
FS="docker compose run --rm -T --no-deps --entrypoint sh odoo -c"
echo "== 1. copying wahy_staging to $COPY"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
docker compose exec -T db createdb -U odoo -O odoo $COPY
docker compose exec -T db sh -c "pg_dump -U odoo wahy_staging | psql -q -U odoo -d $COPY" > $W/copy.log 2>&1
Q $COPY "update ir_mail_server set active=false; update ir_cron set active=false" >/dev/null
$FS "rm -rf /var/lib/odoo/filestore/wahy_s1check && cp -a /var/lib/odoo/filestore/wahy_staging /var/lib/odoo/filestore/wahy_s1check"
echo "== 2. install, upgrade and tests on the copy (sending off)"
$ODOO $OPTS -u wahy_inbox_agents -i wahy_signup --test-enable \
  --test-tags /wahy_signup,/wahy_inbox_agents,/wahy_decision_engine,/wahy_agent_kpi,/wahy_inbox --stop-after-init > $W/tests.log 2>&1
grep -E "CRITICAL|FAIL:|ERROR: Test|odoo.tests.stats|tests when loading" $W/tests.log | cut -c1-200 | tail -25
grep -E "^(\w+Error|AssertionError|odoo\.exceptions)" $W/tests.log | sort | uniq -c | sort -rn | cut -c1-200 | head -10
echo "== 3. what the copy has after the install"
Q $COPY "select name, latest_version, state from ir_module_module where name in ('wahy_inbox_agents','wahy_signup','website') order by name"
Q $COPY "select 'families: ' || count(*) || ', with a registration state: ' || count(registration_state) from wahy_family"
Q $COPY "select 'sign-ups: ' || count(*) from wahy_signup"
Q $COPY "select 'mails queued in the copy (not sent): ' || count(*) from mail_mail where state='outgoing'"
echo "== 4. removing the copy"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
$FS "rm -rf /var/lib/odoo/filestore/wahy_s1check"
echo "== DONE. Staging was not touched."
