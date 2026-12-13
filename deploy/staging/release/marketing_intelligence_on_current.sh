#!/bin/bash
# Adds wahy_marketing_intelligence on top of whatever staging runs now (other commits made on the
# server stay as they are), with a tested backup, a trial install on a copy and automatic rollback.
# Only the module folder is taken from the branch; no other Wahy module is updated.
#   sudo bash -c 'cd /opt/wahy-erp && git fetch -q origin +refs/heads/feature/academy-management:refs/remotes/origin/feature/academy-management &&
#     git show origin/feature/academy-management:deploy/staging/release/marketing_intelligence_on_current.sh > /root/wahy-mi-current.sh &&
#     bash /root/wahy-mi-current.sh'
set -euo pipefail
REPO=/opt/wahy-erp
STAGING=$REPO/deploy/staging
DB=wahy_staging
BRANCH=feature/academy-management
MODULE=wahy_marketing_intelligence
B=/var/backups/wahy-staging-deploy/marketing-$(date -u +%Y%m%d-%H%M%S)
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

echo "== 1. fetching the branch (nothing changes on the server yet)"
git -C $REPO fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
OLD=$(git -C $REPO rev-parse HEAD)
NEW=$(git -C $REPO rev-parse origin/$BRANCH)
git -C $REPO cat-file -e "$NEW:addons/$MODULE/__manifest__.py" || { echo "$MODULE is not on $BRANCH; stopping"; exit 1; }
if git -C $REPO cat-file -e "$OLD:addons/$MODULE/__manifest__.py" 2>/dev/null; then echo "$MODULE is already in the server code; stopping"; exit 1; fi
[ -e $REPO/addons/$MODULE ] && { echo "addons/$MODULE already exists on disk; stopping"; exit 1; }
for dep in wahy_management wahy_respondio; do
  [ -f $REPO/addons/$dep/__manifest__.py ] || { echo "$dep is missing; stopping"; exit 1; }
done
docker compose run --rm -T --no-deps --entrypoint python3 odoo -c "import openpyxl, xlsxwriter, requests" \
  || { echo "python libraries missing in the image; stopping"; exit 1; }
echo "code stays on $OLD ($(git -C $REPO rev-parse --abbrev-ref HEAD)); module taken from $NEW"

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
FILES=$(tar tzf "$B/filestore.tgz" | wc -l)
echo "installed modules live=$COUNT_LIVE copy=$COUNT_COPY, filestore entries=$FILES"
if [ "$COUNT_LIVE" != "$COUNT_COPY" ] || [ "$FILES" -le 1 ]; then
  echo "backup check failed; starting Odoo unchanged"; trap - ERR; docker compose exec -T db dropdb -U odoo --if-exists wahy_restore_check; docker compose start odoo; exit 1
fi

rollback() {
  set +e
  echo "!! FAILED: putting back the code, database and files from $B"
  docker compose stop odoo
  git -C $REPO reset -q --keep "$OLD"
  git -C $REPO rm -r -q --cached --ignore-unmatch addons/$MODULE
  rm -rf $REPO/addons/$MODULE
  docker compose exec -T db dropdb -U odoo --if-exists wahy_restore_check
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

echo "== 4. adding the module folder on top of the server code (nothing else changes)"
git -C $REPO checkout "$NEW" -- addons/$MODULE
git -C $REPO -c user.name="Wahy release" -c user.email="release@wahy.invalid" commit -q --no-verify \
  -m "Add $MODULE (from $BRANCH ${NEW:0:7})" -- addons/$MODULE
git -C $REPO log --oneline -1
git -C $REPO show --stat --format= HEAD | tail -1

echo "== 4b. trial install on the backup copy (live database untouched)"
if ! docker compose run --rm -T --no-deps odoo odoo -d wahy_restore_check -i $MODULE --stop-after-init --no-http > "$B/trial.log" 2>&1 \
   || grep -q CRITICAL "$B/trial.log"; then
  grep -E "CRITICAL|ERROR|Traceback|Error" "$B/trial.log" | tail -15
  echo "!! trial install failed on the copy"
  false
fi
echo "trial install OK"
docker compose exec -T db dropdb -U odoo wahy_restore_check
docker compose run --rm -T --no-deps -u root --entrypoint rm odoo -rf /var/lib/odoo/filestore/wahy_restore_check

echo "== 5. installing $MODULE (no ad account, token or credential is created)"
docker compose run --rm -T --no-deps odoo odoo -d $DB -i $MODULE --stop-after-init --no-http > "$B/install.log" 2>&1
grep -E "CRITICAL|ERROR|Traceback" "$B/install.log" | grep -v markdown2 | tail -15 || true
if grep -q CRITICAL "$B/install.log"; then false; fi

echo "== 6. checking the result (read only)"
docker compose run --rm -T --no-deps odoo odoo shell -d $DB --no-http 2>/dev/null <<'PY' | grep MICHECK
mod = env["ir.module.module"].search([("name", "=", "wahy_marketing_intelligence")])
crons = env["ir.cron"].search([("cron_name", "like", "Wahy Marketing")]) if "cron_name" in env["ir.cron"]._fields else env["ir.cron"].search([("name", "like", "Wahy Marketing")])
print("MICHECK module", mod.state, mod.latest_version)
print("MICHECK kpis", env["wahy.mi.kpi.definition"].search_count([]), "alert rules", env["wahy.mi.alert.rule"].with_context(active_test=False).search_count([]))
print("MICHECK customers with attribution", env["wahy.mi.attribution"].search_count([("model", "=", "first")]), "of", env["wahy.family"].search_count([]))
print("MICHECK scheduled jobs active", [c.active for c in crons])
data = env["wahy.mi.dashboard"].get_data({})
print("MICHECK dashboard kpis", len(data["kpis"]), "leads", data["kpis"]["new_leads"]["value"])
PY

echo "== 7. starting Odoo"
docker compose start odoo
login_ok
trap - ERR
docker compose ps --format '{{.Service}} {{.Status}}'
echo "== DONE: $(git -C $REPO log --oneline -1). Backup: $B"
