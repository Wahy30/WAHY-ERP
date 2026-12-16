#!/bin/bash
# After the sign-up checks: drop the test mails (to @example.com) that were held, then turn the mail queue back on.
#   sudo bash /tmp/sgsrc/scripts/s1after.sh
set -euo pipefail
cd /opt/wahy-erp/deploy/staging
Q() { docker compose exec -T db psql -U odoo -d wahy_staging -Atc "$1"; }
echo "test mails held (not sent): $(Q "select count(*) from mail_mail where state='outgoing' and email_to ilike '%@example.com%'")"
Q "update mail_mail set state='cancel' where state='outgoing' and email_to ilike '%@example.com%' returning id" | wc -l
Q "update ir_cron set active=true where id=(select res_id from ir_model_data where module='mail' and name='ir_cron_mail_scheduler_action') returning id, active"
echo "== mail queue is back on"
