# Staging release checklist (not yet deployed)

Target: https://staging.wahyacademy.online. Keep the public website and old system unchanged until a verified cutover. A production hostname is not approved yet.

## Before purchasing or cutover
- All CI jobs pass, including desktop/mobile native browser and Arabic RTL.
- Review actual screenshots with owner. Obtain approved logo, exact brand colors and icon assets; no invented final logo. Configure company logo, native asset extension and PWA icon; do not patch upstream.
- Confirm VPS owner approval, capacity, backup budget and DNS access. No cost incurred by this document.
- Record existing staging DNS and Worker/custom-domain routing. Do not delete old routing until rollback is documented.
- Pin Odoo and PostgreSQL image digests and record upgrade/rollback policy.

## Server and isolation
- Harden supported Linux host, SSH keys, firewall, unattended security updates; expose only required SSH and HTTPS/HTTP for TLS.
- Separate staging database, DB credentials, Odoo master password and application accounts. No real personal data or external production API keys. Disable database listing/manager access and set exact dbfilter. Never publish PostgreSQL port.
- Persistent PostgreSQL volume and Odoo filestore; tested encrypted offsite backup and restore. Keep staging backups separate.
- Reverse proxy with TLS, correct forwarded headers and Odoo proxy mode; bind upstream to loopback, handle websocket routing according to Odoo 20 deployment mode. Limit requests and monitor health. Restrict staging to authorized testers (e.g. identity-aware access); do not rely on robots.txt.
- Use synthetic data and prevent external email/message/payment sends. Use restricted test credentials only if approved.

## Cutover and phone acceptance
- Test HTTPS on temporary private route first, then update staging DNS and remove conflicting old Worker custom-domain binding only after approval.
- Verify certificate, login, CRUD, access restrictions, DB isolation, redirects and WebSocket behavior; confirm rollback route.
- Check installable native PWA metadata, approved icon, app name and opening on actual iOS Safari and Android Chrome. Browser emulation alone does not establish home-screen installation or push notifications.
- Record commit, image digests, deployment receipt, backup restore result, and reviewer. No production rollout.
