#!/bin/bash
# wahy_links 20.0.1.0.0 (buttons that link subjects, packages, lessons, trials, registrations and trial requests)
# and wahy_signup 20.0.1.2.0 (level and memorised question follow the subject, error replies fixed, a known email
# goes to staff review): install and test on a COPY of the staging database. Staging itself is not touched.
# Sending is off in the copy. The browser journey runs Chrome in a throwaway container.
#   sudo bash /tmp/sgsrc/scripts/s3copy.sh
set -uo pipefail
STAGING=/opt/wahy-erp/deploy/staging
ADDONS=/opt/wahy-erp/addons
SRC=/tmp/sgsrc
W=/tmp/s3copy
COPY=wahy_s3check
cd $STAGING
echo "== 0. checking that staging still has the files this builds on"
BAD=0
while read sum path; do
  have=$(md5sum "$ADDONS/$path" 2>/dev/null | cut -c1-32)
  [ "$have" = "$sum" ] || { echo "!! changed on the server: $path"; BAD=1; }
done < $SRC/base3.md5
[ -e $ADDONS/wahy_links ] && { echo "!! wahy_links already exists on the server"; BAD=1; }
[ $BAD = 0 ] || { echo "!! STOPPED: something changed on the server, nothing was done"; exit 1; }
Q() { docker compose exec -T db psql -U odoo -d "$1" -Atc "$2"; }
rm -rf $W; mkdir -p $W/addons $W/shots; chmod 777 $W/shots
cp -a $SRC/addons/wahy_links $SRC/addons/wahy_signup $W/addons/
grep -h '"version"' $W/addons/wahy_signup/__manifest__.py $W/addons/wahy_links/__manifest__.py
CONF=$(docker compose exec -T odoo sh -c 'cat "${ODOO_RC:-/etc/odoo/odoo.conf}"')
AP=$(echo "$CONF" | grep -E '^\s*addons_path' | head -1 | cut -d= -f2 | tr -d ' \r')
TAGS=${TAGS:-/wahy_links,/wahy_signup,/wahy_management,/wahy_operations,/wahy_billing,/wahy_inbox_agents,/wahy_geo}
FS="docker compose run --rm -T --no-deps --entrypoint sh odoo -c"
echo "== 1. copying wahy_staging to $COPY"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
docker compose exec -T db createdb -U odoo -O odoo $COPY
docker compose exec -T db sh -c "pg_dump -U odoo wahy_staging | psql -q -U odoo -d $COPY" > $W/copy.log 2>&1
Q $COPY "update ir_mail_server set active=false; update ir_cron set active=false" >/dev/null
$FS "rm -rf /var/lib/odoo/filestore/$COPY && cp -a /var/lib/odoo/filestore/wahy_staging /var/lib/odoo/filestore/$COPY"
echo "== 2. install wahy_links, update wahy_signup and the modules it tests with, run the tests (sending off)"
docker compose run --rm -T --no-deps -u root -e WAHY_META_SEND_ENABLED=0 -e WAHY_INBOX_AUTOMATION=0 \
  -v $W/addons:/mnt/s3:ro -v $W/shots:/mnt/shots --entrypoint bash odoo -c "
  for n in 1 2 3; do
    apt-get update -qq > /tmp/apt.log 2>&1
    curl -fsSL --retry 3 -o /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \\
      && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq /tmp/chrome.deb python3-websocket >> /tmp/apt.log 2>&1 \\
      && break
    echo \"browser download try \$n failed\"; sleep 15
  done
  echo \"browser: \$(google-chrome --version 2>/dev/null || echo NOT INSTALLED, browser tests will be skipped)\"
  runuser -u odoo -- /entrypoint.sh odoo -d $COPY --db-filter=^${COPY}\\$ --addons-path=/mnt/s3,$AP --http-port=8099 \
    --max-cron-threads=0 --screenshots=/mnt/shots -i wahy_links \
    -u wahy_signup,wahy_management,wahy_operations,wahy_billing,wahy_inbox_agents,wahy_geo \
    --test-enable --test-tags $TAGS --stop-after-init" > $W/tests.log 2>&1
grep -E "^browser" $W/tests.log | head -3
grep -E "CRITICAL|FAIL:|ERROR: Test|odoo.tests.stats|tests when loading" $W/tests.log | cut -c1-200 | tail -20
grep -E "^(\w+Error|AssertionError|odoo\.exceptions)" $W/tests.log | sort | uniq -c | sort -rn | cut -c1-200 | head -10
echo "== 3. what the copy has after the install"
Q $COPY "select name, latest_version, state from ir_module_module where name in ('wahy_links','wahy_signup') order by name"
Q $COPY "select 'levels tied to a subject: ' || count(distinct level_id) from wahy_reading_level_subject_rel"
Q $COPY "select 'subjects that ask what is memorised: ' || coalesce(string_agg(name->>'en_US', ', '), 'none') from wahy_subject where wahy_signup_memorized_label is not null"
Q $COPY "select 'lessons: ' || count(*) || ', with a subject: ' || count(subject_id) from wahy_session where kind='lesson'"
Q $COPY "select 'trials: ' || count(*) || ', with a subject: ' || count(subject_id) from wahy_session where kind='trial'"
Q $COPY "select 'lessons whose subject differs from their subscription: ' || count(*) from wahy_session s join wahy_subscription u on u.id=s.subscription_id where s.subject_id is distinct from u.subject_id"
Q $COPY "select 'per subject (lessons/trials): ' || coalesce(string_agg(n, ', '), 'none') from (select coalesce(j.name->>'en_US', '(none)') || ' ' || count(*) filter (where s.kind='lesson') || '/' || count(*) filter (where s.kind='trial') n from wahy_session s left join wahy_subject j on j.id=s.subject_id group by 1 order by 1) x" 2>/dev/null || true
Q $COPY "select 'mails queued in the copy (not sent): ' || count(*) from mail_mail where state='outgoing'"
echo "== 4. removing the copy"
docker compose exec -T db dropdb -U odoo --if-exists $COPY
$FS "rm -rf /var/lib/odoo/filestore/$COPY"
echo "== DONE. Staging was not touched."
