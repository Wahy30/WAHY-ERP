#!/bin/bash
# After the checks of 20.0.1.1.0: cancel only the test mails made since the install (newer than the id noted by
# s2deploy.sh and sent to the test addresses @example.com), list them by id, then put the mail queue job back as it was.
#   sudo bash /tmp/sgsrc/scripts/s2after.sh
set -euo pipefail
cd /opt/wahy-erp/deploy/staging
S=/var/backups/wahy-staging-deploy/geo-last/mail.state
[ -s $S ] || { echo "!! no mail state from s2deploy.sh, nothing was done"; exit 1; }
. $S
Q() { docker compose exec -T db psql -U odoo -d wahy_staging -Atc "$1"; }
CRON="(select res_id from ir_model_data where module='mail' and name='ir_cron_mail_scheduler_action')"
TEST="id > $LAST_MAIL_ID and state='outgoing' and email_to ilike '%@example.com%' and email_to not ilike '%@%.%@%'"
echo "test mails made by the checks (id > $LAST_MAIL_ID): $(Q "select coalesce(string_agg(id::text, ', ' order by id), 'none') from mail_mail where $TEST")"
echo "other mails waiting (left as they are): $(Q "select count(*) from mail_mail where state='outgoing' and not ($TEST)")"
Q "update mail_mail set state='cancel' where $TEST returning id" | wc -l | sed 's/^/cancelled: /'
Q "update ir_cron set active='$CRON_ACTIVE' where id=$CRON returning id, active"
echo "== mail queue job is back to how it was before the install (active=$CRON_ACTIVE)"
