#!/usr/bin/env bash
# CI-only recovery exercise. Never run on an actual customer database.
set -euo pipefail
[[ "${CI:-}" == true && "${COMPOSE_PROJECT_NAME:-}" == wahy-ci ]]
umask 077
backup="$(mktemp -d)"
trap 'rm -rf "$backup"' EXIT
docker compose stop odoo
docker compose run --rm -T odoo odoo shell -d wahy_ci <<'PY'
from pathlib import Path
from odoo.tools import config
from hashlib import sha256
teacher = env["wahy.teacher"].search([("name", "=", "Synthetic browser teacher")])
assert len(teacher) == 1 and teacher.max_weekly_minutes == 180
data = b"Wahy synthetic recovery fixture v1"
env["ir.config_parameter"].set_str("ir_attachment.location", "file")
attachment = env["ir.attachment"].create({
    "name": "synthetic-recovery.txt",
    "raw": data,
    "res_model": "wahy.teacher",
    "res_id": teacher.id,
    "mimetype": "text/plain",
})
assert attachment.store_fname
path = Path(config.filestore(env.cr.dbname)) / attachment.store_fname
assert path.read_bytes() == data
assert sha256(attachment.raw.content).digest() == sha256(data).digest(), "source ORM attachment bytes differ"
env.cr.commit()
print("WAHY_BACKUP_SOURCE_OK")
PY

# Quiescent database + matching filestore snapshot.
docker compose exec -T db pg_dump -U odoo -Fc wahy_ci > "$backup/database.dump"
docker compose run --rm -T --no-deps odoo tar -C /var/lib/odoo/filestore/wahy_ci -cf - . > "$backup/filestore.tar"
test -s "$backup/database.dump"
test -s "$backup/filestore.tar"
(cd "$backup" && sha256sum database.dump filestore.tar > SHA256SUMS && sha256sum -c SHA256SUMS)

# Verify the actual public-key encryption helper before restoring.
# Both private keys are ephemeral CI-only keys, never artifacts.
keydir="$(mktemp -d)"
trap 'rm -rf "$backup" "$keydir"' EXIT
age-keygen -o "$keydir/identity.txt"
age-keygen -o "$keydir/wrong.txt"
recipient="$(age-keygen -y "$keydir/identity.txt")"
bash scripts/encrypt_backup.sh "$backup" "$keydir/snapshot.age" "$recipient"
if age --decrypt -i "$keydir/wrong.txt" "$keydir/snapshot.age" >/dev/null 2>&1; then
  echo "Wrong identity unexpectedly decrypted the snapshot" >&2
  exit 1
fi
# Verify recovery from encrypted bytes, not the original plaintext files.
rm -- "$backup/database.dump" "$backup/filestore.tar" "$backup/SHA256SUMS"
age --decrypt -i "$keydir/identity.txt" "$keydir/snapshot.age" |
  tar -C "$backup" -xf - database.dump filestore.tar SHA256SUMS
(cd "$backup" && sha256sum -c SHA256SUMS)
echo "WAHY_BACKUP_ENCRYPTION_OK"

# Restore into a distinct database and filestore; the source remains untouched.
docker compose exec -T db createdb -U odoo -O odoo wahy_restore
docker compose exec -T db pg_restore -U odoo --exit-on-error -d wahy_restore < "$backup/database.dump"
docker compose run --rm -T --no-deps odoo sh -ec 'mkdir -p /var/lib/odoo/filestore/wahy_restore; tar -C /var/lib/odoo/filestore/wahy_restore -xf -' < "$backup/filestore.tar"

docker compose run --rm -T odoo odoo shell -d wahy_restore <<'PY'
from pathlib import Path
from odoo.tools import config
assert env.cr.dbname == "wahy_restore"
teacher = env["wahy.teacher"].search([("name", "=", "Synthetic browser teacher")])
assert len(teacher) == 1 and teacher.max_weekly_minutes == 180
attachment = env["ir.attachment"].search([
    ("res_model", "=", "wahy.teacher"), ("res_id", "=", teacher.id),
    ("name", "=", "synthetic-recovery.txt")
])
assert len(attachment) == 1 and attachment.store_fname
restored_bytes = attachment.raw.content
assert restored_bytes == b"Wahy synthetic recovery fixture v1", "restored ORM attachment bytes differ"
path = Path(config.filestore(env.cr.dbname)) / attachment.store_fname
assert path.read_bytes() == restored_bytes, "restored filestore bytes differ"
assert env["ir.module.module"].search_count([
    ("name", "in", ["account", "wahy_core", "wahy_teachers"]), ("state", "=", "installed")
]) == 3
assert env["ir.config_parameter"].get_str("web.web_app_name") == "Wahy ERP"
print("WAHY_BACKUP_RESTORE_OK")
PY
echo "Recovery verified; temporary archive is deleted; no database artifact published."
