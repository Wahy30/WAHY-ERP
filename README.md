# WAHY-ERP
Native Odoo 20 Community ERP for Wahy Academy. The legacy React/Worker/D1 project is a business reference.

**Academy operations pilot.** Public repository: synthetic data only; no credentials, personal data, real financial records or backups.

## Local development
Docker Engine and Compose v2 required.
```sh
cp .env.example .env
# Set a unique local password in .env
docker compose up -d --wait db
docker compose run --rm odoo odoo -d wahy_dev -i wahy_operations --without-demo --stop-after-init
docker compose up -d odoo
```
Open http://127.0.0.1:8069/web/login. Change initial admin credentials before any external access. This configuration binds only to loopback; do not expose publicly.
Stop the running odoo service before upgrading the local database:
```sh
docker compose stop odoo
docker compose run --rm odoo odoo -d wahy_dev -u wahy_core,wahy_teachers,wahy_operations --stop-after-init
docker compose up -d odoo
```
The dated official Odoo image is 20.0-20261203; PostgreSQL 16 uses a floating patch tag until digests are recorded. No upstream core patches. See [foundation plan](docs/FOUNDATION.md).


## Academy operations

Open Wahy Academy → Wahy Home. The launcher shows sections available to the signed-in role.

- **Dashboard** shows live counts for accessible operational records, with links to the filtered lists.
- **Sales and Customers** covers native Odoo Contacts, students paying for themselves or sponsored by a customer, the non-financial pipeline, trials, follow-up tasks, manual conversation records and broadcast drafts. Draft audiences respect the recorded marketing opt-out.
- **Education** covers the teacher directory and availability records, subscriptions, recurring lesson generation, attendance, progress reports and monthly teacher activity. A linked teacher login sees its assigned sessions and students, records attendance, and edits its own report drafts. Generation covers the next 14 calendar days at the subscription's time zone. Conflicting teacher or student bookings are rejected by PostgreSQL.
- **Reports** offers operational attendance and pipeline analysis with native pivot and graph views.
- **Settings** includes personal preferences, subject configuration, system health, the native family import entry point and user administration for technical administrators.

For a database that already uses the foundation, stop the web service and run the install command above with its database name. For updates after installation use the upgrade command. Odoo's native importer accepts family CSV/XLSX and External IDs. The SQLite migration and communication controls are documented in [Operations setup](docs/OPERATIONS.md).

The operations addon excludes Accounting and financial metrics. Live integrations are opt-in. Broadcasts remain audience previews and drafts. Teacher availability is recorded separately from the teacher/student overlap check. Future bookings require an active teacher and student, and respect the teacher's weekly limit in their local time zone (Monday to Sunday, with zero meaning unlimited). Cancelled and rescheduled originals do not use that capacity.
