#!/bin/bash
# Staging release with a full backup and automatic rollback.
# Run from the latest branch without changing the checkout first:
#   sudo bash -c 'cd /opt/wahy-erp && git fetch -q origin +refs/heads/feature/academy-management:refs/remotes/origin/feature/academy-management &&
#     git show origin/feature/academy-management:deploy/staging/release/release.sh > /tmp/wahy-release.sh &&
#     bash /tmp/wahy-release.sh'
set -euo pipefail
REPO=/opt/wahy-erp
STAGING=$REPO/deploy/staging
HERE=$STAGING/release
DB=wahy_staging
BRANCH=feature/academy-management
NEW_MODS=om_helpdesk,odoo_zoom_meet_integration,odoo_google_meet_integration,hr_payroll_community,hr_payroll_account_community,wahy_helpdesk,wahy_meetings,wahy_payroll,survey,survey_export_xlsx,schedule_survey,hr_holidays,oh_appraisal,employee_documents_expiry,web_pivot_computed_measure,schedule_activity_to_multiple_users,wahy_hr_links
UPD_MODS=wahy_management,wahy_meetings,wahy_helpdesk,wahy_payroll
B=/var/backups/wahy-staging-deploy/release-$(date -u +%Y%m%d-%H%M%S)
SRC=$(mktemp -d /tmp/wahy-src.XXXXXX)
cd $STAGING
git config --global --get-all safe.directory 2>/dev/null | grep -qx $REPO || git config --global --add safe.directory $REPO

login_ok() {
  for i in $(seq 1 24); do
    if docker compose exec -T odoo python3 -c "import urllib.request as u; exit(0 if u.urlopen('http://localhost:8069/web/login', timeout=10).status == 200 else 1)" 2>/dev/null; then
      echo "login page 200"; return 0
    fi
    sleep 5
  done
  return 1
}

echo "== 1. fetching sources (nothing changes on the server yet)"
fetch() {  # repo sha modules...
  local repo=$1 sha=$2; shift 2
  local dir=$SRC/$(echo $repo | tr / _)
  git init -q "$dir"
  git -C "$dir" remote add origin "https://github.com/$repo.git"
  git -C "$dir" sparse-checkout set "$@"
  git -C "$dir" fetch -q --depth 1 --filter=blob:none origin "$sha"
  git -C "$dir" checkout -q FETCH_HEAD
  for m in "$@"; do test -f "$dir/$m/__manifest__.py" || { echo "missing $m in $repo"; exit 1; }; done
  echo "$repo $sha $*" >> $SRC/list.txt
}
fetch odoomates/odooapps 96aca80c9b9fd326f6059205079792b3d0899597 om_helpdesk
fetch CybroOdoo/CybroAddons 5c33912a47821a21a6d43a0be2f8a5f528683ea8 odoo_zoom_meet_integration odoo_google_meet_integration survey_export_xlsx schedule_survey employee_documents_expiry schedule_activity_to_multiple_users
fetch CybroOdoo/OpenHRMS 76f21727e336e263ab9f8d50cbae96c7365aec1c hr_payroll_community hr_payroll_account_community oh_appraisal
fetch OCA/web b82554c118d201db00401c5ae6fa8b71404bc8f5 web_pivot_computed_measure
git -C $REPO fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
OLD=$(git -C $REPO rev-parse HEAD)
NEW=$(git -C $REPO rev-parse origin/$BRANCH)
git -C $REPO merge-base --is-ancestor $OLD $NEW || { echo "server checkout is not behind $BRANCH; stopping"; exit 1; }
echo "code: $OLD -> $NEW"

echo "== 2. stopping Odoo and taking a full backup to $B"
install -d -m 700 "$B"
echo "$OLD" > "$B/code-commit.txt"
git -C $REPO status --porcelain > "$B/code-local-changes.txt"
cp -a $STAGING/Caddyfile "$B/Caddyfile"
docker compose stop odoo
trap 'echo "!! backup step failed; starting Odoo unchanged"; docker compose start odoo' ERR
docker compose exec -T db pg_dump -U odoo -Fc $DB > "$B/database.dump"
docker compose run --rm -T --no-deps -u root -v "$B:/backup" --entrypoint tar odoo \
  czf /backup/filestore.tgz -C /var/lib/odoo/filestore $DB
(cd "$B" && sha256sum database.dump filestore.tgz > SHA256SUMS && ls -la)

echo "== 3. testing the backup before changing anything"
docker compose exec -T db dropdb -U odoo --if-exists wahy_restore_check
docker compose exec -T db createdb -U odoo -O odoo wahy_restore_check
docker compose exec -T db pg_restore -U odoo -d wahy_restore_check --no-owner < "$B/database.dump" || echo "(restore printed warnings)"
COUNT_LIVE=$(docker compose exec -T db psql -U odoo -d $DB -Atc "select count(*) from ir_module_module where state='installed'")
COUNT_COPY=$(docker compose exec -T db psql -U odoo -d wahy_restore_check -Atc "select count(*) from ir_module_module where state='installed'")
docker compose exec -T db dropdb -U odoo wahy_restore_check
FILES=$(tar tzf "$B/filestore.tgz" | wc -l)
echo "installed modules live=$COUNT_LIVE copy=$COUNT_COPY, filestore entries=$FILES"
if [ "$COUNT_LIVE" != "$COUNT_COPY" ] || [ "$FILES" -le 1 ]; then
  echo "backup check failed; starting Odoo unchanged"; trap - ERR; docker compose start odoo; exit 1
fi

rollback() {
  set +e
  echo "!! FAILED: putting back the code, database and files from $B"
  docker compose stop odoo
  git -C $REPO reset -q --keep "$OLD"
  cp -a "$B/Caddyfile" $STAGING/Caddyfile
  docker compose exec -T db psql -U odoo -d postgres -qc "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB' and pid <> pg_backend_pid()" >/dev/null
  docker compose exec -T db dropdb -U odoo $DB
  docker compose exec -T db createdb -U odoo -O odoo $DB
  docker compose exec -T db pg_restore -U odoo -d $DB --no-owner < "$B/database.dump"
  docker compose run --rm -T --no-deps -u root -v "$B:/backup" --entrypoint sh odoo -c \
    "rm -rf /var/lib/odoo/filestore/wahy_staging && tar xzf /backup/filestore.tgz -C /var/lib/odoo/filestore && chown -R odoo:odoo /var/lib/odoo/filestore/wahy_staging"
  docker compose start odoo
  if login_ok; then echo "== ROLLED BACK. Staging is back on $OLD."; else echo "!! rollback finished but the login page does not answer"; fi
  exit 1
}
trap rollback ERR

echo "== 4. updating the code (the server's Caddyfile change stays)"
git -C $REPO merge -q --ff-only "$NEW"
cmp -s "$B/Caddyfile" $STAGING/Caddyfile || cp -a "$B/Caddyfile" $STAGING/Caddyfile
git -C $REPO log --oneline -1

echo "== 5. vendoring third-party modules"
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

echo "== 6. installing new modules and updating Wahy"
docker compose run --rm -T --no-deps odoo odoo -d $DB -i $NEW_MODS -u $UPD_MODS --stop-after-init --no-http > "$B/install.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi

echo "== 7. keeping scheduled survey sending off until it is reviewed"
docker compose run --rm -T --no-deps odoo odoo shell -d $DB --no-http 2>/dev/null <<'PY' | grep HARDENED
cron = env.ref("schedule_survey.ir_cron_survey_scheduler_action", raise_if_not_found=False)
if cron:
    cron.active = False
env.cr.commit()
print("HARDENED survey scheduler active:", bool(cron and cron.active))
PY

echo "== 8. AI chat settings (Gemini 3.5 Flash Lite, one decision at a time, no image or web tools)"
docker compose run --rm -T --no-deps odoo odoo shell -d $DB --no-http < $HERE/ai_fix.py 2>/dev/null | grep AIFIX || echo "AI step printed nothing"

echo "== 9. starting Odoo"
docker compose start odoo
login_ok
trap - ERR
docker compose ps --format '{{.Service}} {{.Status}}'

echo "== 10. lesson numbers for the Zoom decision"
docker compose exec -T db psql -U odoo -d $DB -At < $HERE/peak_lessons.sql || true
rm -rf "$SRC"
echo "== DONE on $NEW. Backup: $B"
