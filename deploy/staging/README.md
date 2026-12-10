# Private staging installation (not yet deployed)

This is a candidate configuration, not a live service. Only synthetic data. No production endpoints, real contacts, payments or tokens. The proxy uses a separate HTTP Basic gateway password in addition to the Odoo login. Database and Odoo ports are not published. The current single-process Odoo deployment is intended for small staging tests, not production.

## Prepare (requires owner-approved VPS)
- Verify supported Linux, Docker Engine/Compose, firewall and domain routing. Review existing staging DNS and Worker bindings; do not change them yet. Use a separate temporary test hostname first if available.
- Pin exact image digests for all three images before the actual deployment; dated Odoo and floating PostgreSQL/Caddy tags below are candidates only.
- In this directory copy .env.example to .env, chmod 600 .env. Set unique random DB password, gateway user, gateway bcrypt hash (generate interactively with the chosen Caddy image's `caddy hash-password`; single-quote the hash in .env so dollar signs are literal). No real passwords in Git or chat.
- `umask 077; mkdir -p private; chmod 700 private; cp odoo.conf.example private/odoo.conf`. Replace the placeholder master password with an independent random value. Set the config to 0644 inside the protected directory so the non-root Odoo container can read the bind mount.
- Run `docker compose config -q`. Start only db, not proxy.

## Initialize isolated database
```sh
docker compose up -d --wait db
docker compose run --rm odoo odoo -d wahy_staging -i wahy_teachers,account --without-demo=all --stop-after-init
```
Set the initial Odoo administrator password before opening the proxy. Use an interactive hidden prompt; never pass a literal password on the command line.
```sh
docker compose run --rm odoo odoo shell -d wahy_staging
```
In the Odoo shell:
```python
from getpass import getpass
password = getpass("New unique staging admin password: ")
assert len(password) >= 16
admin = env.ref("base.user_admin")
admin.write({"login": "admin", "password": password, "tz": "Africa/Cairo"})
env.cr.commit()
del password
```
Exit the shell. Verify admin password and synthetic-only database. Cron is disabled intentionally. Network egress for the Odoo process is not fully blocked by this compose file; enforce outbound policy on the host before any integration/real data testing. No outbound credentials configured.

## Open privately and verify
- Configure temporary DNS route and TLS only after explicit approval and record rollback. If using Cloudflare, ensure origin TLS is validated, avoid Flexible mode, and verify ACME reachability. The Basic gateway is a staging-only control and not final production authentication.
- `docker compose up -d`. Verify HTTPS and gateway challenge before Odoo login, login, native list/form CRUD, Arabic and PWA on actual phone. Check session behavior and websocket functionality. A login or TLS failure blocks cutover.
- Record commit, digests, test results and backup/restore verification. No automatic deployment from public GitHub Actions. Never point live ERP DNS at this setup. See ../../docs/STAGING.md.

## Manual encrypted backup (after CI and owner approval)
Install age and flock on the host. Generate the recovery identity on a separate trusted machine and store it securely in two independent locations; only its public age recipient is used by the server. Provision a private mode-0700 temporary directory on encrypted storage and an output directory outside the Git checkout. Schedule a maintenance window, prohibit concurrent Odoo shells, upgrades, direct SQL, or integration writes, and run `WAHY_BACKUP_WORKDIR=/path/to/private-work bash backup.sh /path/to/new-snapshot.age age1PUBLICRECIPIENT` from this directory with the real public recipient. This temporarily stops Odoo, captures a consistent DB/filestore snapshot, restarts Odoo, encrypts and removes temporary files. It refuses to overwrite existing outputs. The operator must independently check service health and transfer ciphertext to an approved offsite destination, confirm its checksum and test recovery. A process or host crash can leave a temporary snapshot or stopped Odoo; monitor and recover manually. No schedule, offsite storage or key has been provisioned. CI uses a temporary key and synthetic data only.

## Release preflight
The staging runtime CI artifact includes the exact image repository digests used by the tested containers. Before the authorized host starts, set ODOO_IMAGE, POSTGRES_IMAGE and CADDY_IMAGE to their corresponding tested repository@sha256 values, then run `bash preflight.sh`. This local read-only check requires a private config, independent strong credentials, pinned images, the approved staging hostname, and isolated ports. It is not a deployment command and does not verify host hardening, real DNS, public certificate, external backup or owner approval. The script itself has not yet run on the real host. For a temporary test hostname, review the hostname check explicitly instead of bypassing it silently.
