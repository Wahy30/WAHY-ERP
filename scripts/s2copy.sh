#!/bin/bash
# Version 20.0.1.1.0 (country, state, WhatsApp code and time zone from Odoo): install and test on a COPY of the
# staging database. Staging itself is not touched. Real sending is off in the copy (WhatsApp and inbox automation
# switched off, mail servers and scheduled jobs disabled).
# The browser tests run Chrome inside a throwaway container (Chrome is downloaded there and removed with it).
# Pictures of each form step are put, for review only, in a temporary folder that s2pics-off.sh removes.
#   sudo bash /tmp/sgsrc/scripts/s2copy.sh
set -uo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADDONS=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
W=/tmp/s2copy
COPY=wahy_s2check
PICS=$ADDONS/wahy_signup/static/review
cd $STAGING
echo "== 0. checking that staging still has the files this builds on"
BAD=0
while read sum path; do
  have=$(md5sum "$ADDONS/$path" 2>/dev/null | cut -c1-32)
  [ "$have" = "$sum" ] || { echo "!! changed on the server: $path"; BAD=1; }
done < $SRC/base.md5
[ -e $ADDONS/wahy_geo ] && { echo "!! wahy_geo already exists on the server"; BAD=1; }
[ $BAD = 0 ] || { echo "!! STOPPED: something changed on the server, nothing was done"; exit 1; }
Q() { docker compose exec -T db psql -U odoo -d "$1" -Atc "$2"; }
rm -rf $W; mkdir -p $W/addons $W/shots; chmod 777 $W/shots
cp -a $SRC/addons/. $W/addons/
grep -h '"version"' $W/addons/wahy_signup/__manifest__.py $W/addons/wahy_geo/__manifest__.py
CONF=$(docker compose exec -T odoo sh -c 'cat "${ODOO_RC:-/etc/odoo/odoo.conf}"')
AP=$(echo "$CONF" | grep -E '^\s*addons_path' | head -1 | cut -d= -f2 | tr -d ' \r')
TAGS=${TAGS:-/wahy_signup,/wahy_geo,/wahy_inbox_agents,/wahy_decision_engine,/wahy_agent_kpi,/wahy_inbox,/wahy_respondio}
OPTS="-d $COPY --db-filter=^${COPY}\$ --addons-path=/mnt/s2,$AP --http-port=8099 --max-cron-threads=0 --screenshots=/mnt/shots"
RUN="docker compose run --rm -T --no-deps -u root -e WAHY_META_SEND_ENABLED=0 -e WAHY_INBOX_AUTOMATION=0 -v $W/addons:/mnt/s2:ro -v $W/shots:/mnt/shots --entrypoint bash odoo -c"
FS="docker compose run --rm -T --no-deps --entrypoint sh odoo -c"
echo "== 1. copying wahy_staging to $COPY"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
docker compose exec -T db createdb -U odoo -O odoo $COPY
docker compose exec -T db sh -c "pg_dump -U odoo wahy_staging | psql -q -U odoo -d $COPY" > $W/copy.log 2>&1
Q $COPY "update ir_mail_server set active=false; update ir_cron set active=false" >/dev/null
$FS "rm -rf /var/lib/odoo/filestore/$COPY && cp -a /var/lib/odoo/filestore/wahy_staging /var/lib/odoo/filestore/$COPY"
echo "== 2. install wahy_geo, update wahy_signup, run the tests and the browser journey (sending off)"
$RUN "
  # Chrome for the browser tests, tried up to 3 times. If it can't be fetched, the other tests still run.
  for n in 1 2 3; do
    apt-get update -qq > /tmp/apt.log 2>&1
    curl -fsSL --retry 3 -o /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \\
      && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq /tmp/chrome.deb python3-websocket >> /tmp/apt.log 2>&1 \\
      && break
    echo \"browser download try \$n failed\"; tail -3 /tmp/apt.log; sleep 15
  done
  echo \"browser: \$(google-chrome --version 2>/dev/null || echo NOT INSTALLED, browser tests will be skipped)\"
  runuser -u odoo -- /entrypoint.sh odoo $OPTS -i wahy_geo -u wahy_signup --test-enable --test-tags $TAGS --stop-after-init" > $W/tests.log 2>&1
grep -E "^browser|browser download" $W/tests.log | head -8
grep -E "CRITICAL|FAIL:|ERROR: Test|odoo.tests.stats|tests when loading|skipped" $W/tests.log | cut -c1-200 | tail -30
grep -E "^(\w+Error|AssertionError|odoo\.exceptions)" $W/tests.log | sort | uniq -c | sort -rn | cut -c1-200 | head -10
echo "== 3. what the copy has after the update"
Q $COPY "select name, latest_version, state from ir_module_module where name in ('wahy_signup','wahy_geo') order by name"
Q $COPY "select 'state time zones: ' || count(*) from wahy_state_timezone"
Q $COPY "select 'old sign-ups kept: ' || count(*) || ', their heard-from carried over: ' || count(heard_source_id) from wahy_signup"
Q $COPY "select 'old student lines: ' || count(*) || ', reading level carried over: ' || count(level_id) from wahy_signup_student"
Q $COPY "select 'mails queued in the copy (not sent): ' || count(*) from mail_mail where state='outgoing'"
echo "== 4. pictures of the form for review (temporary folder, removed by s2pics-off.sh)"
rm -rf $PICS; install -d -m 755 $PICS
find $W/shots -name '*.png' | while read f; do
  n=$(basename "$f" | sed -E 's/^wahy_([0-9]_[a-z_]+)_[0-9_]+_test_journey_(desktop|phone_360)\.png$/\2_\1.png/')
  install -m 644 "$f" "$PICS/$n"
done
chown -R --reference=$ADDONS/wahy_signup $PICS
ls $PICS | tr '\n' ' '; echo
echo "== 5. removing the copy"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
$FS "rm -rf /var/lib/odoo/filestore/$COPY"
echo "== DONE. Staging was not touched."
