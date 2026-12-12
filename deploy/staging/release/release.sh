#!/bin/bash
# One-step staging release: backup, code, new modules, AI settings, checks.
# Run on the server as:  sudo bash /opt/wahy-erp/deploy/staging/release/release.sh
set -euo pipefail
REPO=/opt/wahy-erp
HERE=$REPO/deploy/staging/release
DB=wahy_staging
BRANCH=feature/academy-management
NEW_MODS=om_helpdesk,odoo_zoom_meet_integration,odoo_google_meet_integration,hr_payroll_community,hr_payroll_account_community,wahy_helpdesk,wahy_meetings,wahy_payroll,survey,survey_export_xlsx,schedule_survey,hr_holidays,oh_appraisal,employee_documents_expiry,web_pivot_computed_measure,schedule_activity_to_multiple_users
UPD_MODS=wahy_management
B=/var/backups/wahy-staging-deploy/release-$(date -u +%Y%m%d-%H%M%S)
SRC=$(mktemp -d)
cd $REPO/deploy/staging

echo "== 1. fetching third-party sources (nothing changes on the server yet)"
fetch() {  # repo sha modules...
  local repo=$1 sha=$2; shift 2
  local dir=$SRC/$(echo $repo | tr / _)
  git init -q "$dir"
  git -C "$dir" remote add origin "https://github.com/$repo.git"
  git -C "$dir" sparse-checkout set "$@"
  git -C "$dir" fetch -q --depth 1 origin "$sha"
  git -C "$dir" checkout -q FETCH_HEAD
  for m in "$@"; do test -f "$dir/$m/__manifest__.py" || { echo "missing $m in $repo"; exit 1; }; done
  echo "$repo $sha $*" >> $SRC/list.txt
}
fetch odoomates/odooapps 96aca80c9b9fd326f6059205079792b3d0899597 om_helpdesk
fetch CybroOdoo/CybroAddons 5c33912a47821a21a6d43a0be2f8a5f528683ea8 odoo_zoom_meet_integration odoo_google_meet_integration survey_export_xlsx schedule_survey employee_documents_expiry schedule_activity_to_multiple_users
fetch CybroOdoo/OpenHRMS 76f21727e336e263ab9f8d50cbae96c7365aec1c hr_payroll_community hr_payroll_account_community oh_appraisal
fetch OCA/web b82554c118d201db00401c5ae6fa8b71404bc8f5 web_pivot_computed_measure

echo "== 2. updating the code to $BRANCH (the Caddyfile change on the server is left alone)"
git config --global --get-all safe.directory | grep -qx $REPO || git config --global --add safe.directory $REPO
git -C $REPO fetch -q origin $BRANCH
git -C $REPO merge -q --ff-only origin/$BRANCH
git -C $REPO log --oneline -1

echo "== 3. stopping Odoo and backing up to $B"
install -d -m 700 "$B"
docker compose stop odoo
trap 'echo "!! FAILED: starting Odoo again. Backup: $B"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
(cd "$B" && sha256sum database.dump > SHA256SUMS && ls -la)

echo "== 4. vendoring third-party modules"
while read repo sha mods; do
  name=$(echo $repo | tr / -)-${sha:0:12}; VD=$REPO/addons/.vendor/$name; src=$SRC/$(echo $repo | tr / _)
  install -d "$VD"; printf 'Repository: https://github.com/%s\nCommit: %s\n' "$repo" "$sha" > "$VD/UPSTREAM"
  for m in $mods; do
    if [ -e "$REPO/addons/$m" ]; then echo "keep existing $m"; continue; fi
    cp -a "$src/$m" "$VD/$m"; ln -s ".vendor/$name/$m" "$REPO/addons/$m"
    grep -qx "/addons/$m" $REPO/.git/info/exclude || echo "/addons/$m" >> $REPO/.git/info/exclude
  done
  chown -R root:root "$VD"
done < $SRC/list.txt

echo "== 5. installing new modules and updating Wahy"
docker compose run --rm -T --no-deps odoo odoo -d $DB -i $NEW_MODS -u $UPD_MODS --stop-after-init --no-http > "$B/install.log" 2>&1 || true
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi

echo "== 5b. keeping scheduled survey sending off until Ahmed reviews it"
docker compose run --rm -T --no-deps odoo odoo shell -d $DB --no-http 2>/dev/null <<'PY' | grep HARDENED
cron = env.ref("schedule_survey.ir_cron_survey_scheduler_action", raise_if_not_found=False)
if cron:
    cron.active = False
env.cr.commit()
print("HARDENED survey scheduler active:", bool(cron and cron.active))
PY

echo "== 6. AI chat settings (Gemini 3.5 Flash Lite, one decision at a time, no image or web tools)"
docker compose run --rm -T --no-deps odoo odoo shell -d $DB --no-http < $HERE/ai_fix.py 2>/dev/null | grep AIFIX || echo "AI step printed nothing"

echo "== 7. lesson numbers for the Zoom decision"
docker compose exec -T db psql -U odoo -d $DB -At < $HERE/peak_lessons.sql

trap - ERR
docker compose start odoo
sleep 20
docker compose ps --format '{{.Service}} {{.Status}}'
docker compose exec -T odoo python3 -c "import urllib.request as u; print('login page', u.urlopen('http://localhost:8069/web/login').status)"
rm -rf "$SRC"
echo "== DONE. Backup: $B"
echo "   To undo: docker compose stop odoo; docker compose exec -T db pg_restore -U odoo -d $DB --clean --if-exists < $B/database.dump; docker compose start odoo"
