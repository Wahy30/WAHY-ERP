# WAHY-ERP
Native Odoo 20 Community ERP for Wahy Academy. The old React/Worker/D1 project remains a business reference, not a runtime dependency.

**Foundation experiment only. Not production-ready.** Public repository: synthetic data only; no credentials, personal data, real financial records or backups.

## Local development
Docker Engine and Compose v2 required.
```sh
cp .env.example .env
# Set a unique local password in .env
docker compose up -d --wait db
docker compose run --rm odoo odoo -d wahy_dev -i wahy_teachers,account --without-demo=all --stop-after-init
docker compose up -d odoo
```
Open http://127.0.0.1:8069/web/login. Change initial admin credentials before any external access. This configuration binds only to loopback; do not expose publicly.
Stop the running odoo service before upgrading the local database:
```sh
docker compose stop odoo
docker compose run --rm odoo odoo -d wahy_dev -u wahy_core,wahy_teachers --stop-after-init
docker compose up -d odoo
```
The dated official Odoo image is 20.0-20261203; PostgreSQL 16 uses a floating patch tag until digests are recorded. No upstream core patches. See [foundation plan](docs/FOUNDATION.md).
