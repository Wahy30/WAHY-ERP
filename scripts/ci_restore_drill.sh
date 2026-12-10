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
assert sha256(attachment.raw).digest() == sha256(data).digest()
env.cr.commit()
print("WAHY_BACKUP_SOURCE_OK")
PY

# Quiescent database + matching filestore snapshot.
docker compose exec -T db pg_dump -U odoo -Fc wahy_ci > "$backup/database.dump"
docker compose run --rm -T --no-deps odoo tar -C /var/lib/odoo/filestore/wahy_ci -cf - . > "$backup/filestore.tar"
test -s "$backup/database.dump"
test -s "$backup/filestore.tar"
(cd "$backup" && sha256sum database.dump filestore.tar > SHA256SUMS && sha256sum -c SHA256SUMS)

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
assert attachment.raw == b"Wahy synthetic recovery fixture v1"
path = Path(config.filestore(env.cr.dbname)) / attachment.store_fname
assert path.read_bytes() == attachment.raw
assert env["ir.module.module"].search_count([
    ("name", "in", ["account", "wahy_core", "wahy_teachers"]), ("state", "=", "installed")
]) == 3
assert env["ir.config_parameter"].get_str("web.web_app_name") == "Wahy ERP"
print("WAHY_BACKUP_RESTORE_OK")
PY
echo "Recovery verified; temporary archive is deleted; no database artifact published."
