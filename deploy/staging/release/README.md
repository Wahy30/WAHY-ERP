# Staging release

`sudo bash /opt/wahy-erp/deploy/staging/release/release.sh`

1. Fetches the pinned third-party sources first; nothing changes if GitHub can't be reached.
2. Fast-forwards the server checkout to `feature/academy-management`.
3. Stops Odoo and dumps the database to `/var/backups/wahy-staging-deploy/release-*`.
4. Vendors om_helpdesk, the Cybrosys Zoom and Google Meet integrations, OpenHRMS payroll and appraisal, and the round-2 free modules (survey export and scheduling, document expiry, activity to several users, pivot computed measures) under `addons/.vendor`. Scheduled survey sending is switched off.
5. Installs wahy_helpdesk, wahy_meetings, wahy_payroll and updates wahy_management.
6. Applies the AI chat settings in `ai_fix.py` (no key is read out or changed).
7. Prints the most lessons running at the same time, for the Zoom plan decision.

No credentials are set. Payment providers, follow-up emails and statement emails stay off.
