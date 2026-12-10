#!/usr/bin/env bash
# Run on the authorized staging host BEFORE starting any public service.
# Read-only checks; never prints secrets or changes DNS.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
[[ "${COMPOSE_PROJECT_NAME:-wahy-staging}" == wahy-staging ]]
[[ -f .env && ! -L .env && "$(stat -c '%a' .env)" == 600 ]]
[[ -d private && ! -L private && "$(stat -c '%a' private)" == 700 ]]
[[ -f private/odoo.conf && ! -L private/odoo.conf ]]
command -v docker >/dev/null
command -v python3 >/dev/null
command -v age >/dev/null
command -v flock >/dev/null
docker compose config -q
docker compose config --format json | python3 -c '
import json, re, sys, configparser
c = json.load(sys.stdin)
s = c["services"]
def require(ok, message):
    if not ok:
        raise SystemExit(message)
require(c["name"] == "wahy-staging", "Wrong compose project")
require(not s["db"].get("ports") and not s["odoo"].get("ports"), "Database or Odoo published")
require(c["networks"]["backend"]["internal"], "Backend is not isolated")
require({int(p["target"]) for p in s["proxy"]["ports"]} == {80,443}, "Wrong proxy ports")
for service in ("db", "odoo", "proxy"):
    require(re.search(r"@sha256:[a-f0-9]{64}$", s[service]["image"]), "Image not pinned: " + service)
p = s["db"]["environment"]["POSTGRES_PASSWORD"]
require(len(p) >= 32 and len(set(p)) >= 12, "DB password must be independently generated and strong")
require(p == s["odoo"]["environment"]["PASSWORD"], "Database credentials mismatch")
proxy = s["proxy"]["environment"]
require(proxy["STAGING_HOST"] == "staging.wahyacademy.online", "Unexpected staging hostname")
# Compose config serializes literal dollar signs as doubled dollars, in JSON as well as YAML.
# Undo exactly one serialization layer; malformed input stays malformed.
gateway_hash = proxy["STAGING_GATE_HASH"].replace("$", "$")
require(bool(re.fullmatch(r"\$2[aby]\$(0[4-9]|[12][0-9]|3[01])\$[./A-Za-z0-9]{53}", gateway_hash)), "Missing valid bcrypt gateway hash")
conf = configparser.ConfigParser(interpolation=None)
require(bool(conf.read("private/odoo.conf")), "Missing Odoo config")
o = conf["options"]
master = o["admin_passwd"]
require(len(master) >= 32 and len(set(master)) >= 12 and master != p and "REPLACE" not in master, "Invalid independent master password")
require(o.get("http_interface") == "0.0.0.0", "Wrong internal HTTP bind")
require(not o.getboolean("list_db") and o["dbfilter"] == "^wahy_staging$", "Database selection not locked")
require(o.getboolean("proxy_mode") and o.getint("max_cron_threads") == 0, "Unsafe staging options")
print("WAHY_STAGING_PREFLIGHT_OK")
'
echo "Local config checks passed; separate host security, DNS, TLS, backup destination and owner approval still required."
