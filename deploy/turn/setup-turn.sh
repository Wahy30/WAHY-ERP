#!/bin/bash
# Self-hosted TURN relay (coturn) for Odoo Discuss lesson calls on mobile data.
# Run on the server:  sudo bash setup-turn.sh
set -euo pipefail
D=/opt/wahy-turn
STAGING=/opt/wahy-erp/deploy/staging
DB=wahy_staging
IMAGE=coturn/coturn:4.19.2
PORT=3478
RELAY_MIN=49160
RELAY_MAX=49260
B=/var/backups/wahy-staging-deploy/turn-$(date -u +%Y%m%d-%H%M%S)
install -d -m 700 "$D" "$B"
cd $STAGING

echo "== 1. backup of the current call settings and firewall"
docker compose exec -T db psql -U odoo -d $DB -Atc "select id, server_type, uri, coalesce(username,'') from mail_ice_server" > "$B/ice-servers-before.txt"
(command -v ufw >/dev/null && ufw status verbose || echo "ufw not installed") > "$B/firewall-before.txt"
[ -f "$D/turnserver.conf" ] && cp -a "$D/turnserver.conf" "$B/" || true
cat "$B/ice-servers-before.txt" "$B/firewall-before.txt"

echo "== 2. relay settings"
PUBLIC_IP=$(ip -4 route get 1.1.1.1 | awk '{for(i=1;i<=NF;i++) if ($i=="src") print $(i+1)}')
[ -f "$D/secret" ] || (umask 077; openssl rand -hex 24 > "$D/secret")
SECRET=$(cat "$D/secret")
umask 077
cat > "$D/turnserver.conf" <<CONF
listening-port=$PORT
listening-ip=$PUBLIC_IP
external-ip=$PUBLIC_IP
relay-ip=$PUBLIC_IP
min-port=$RELAY_MIN
max-port=$RELAY_MAX
realm=wahyacademy.online
fingerprint
lt-cred-mech
user=wahy:$SECRET
no-tls
no-dtls
no-cli
no-multicast-peers
no-loopback-peers
stale-nonce=600
user-quota=12
total-quota=200
max-bps=3000000
denied-peer-ip=0.0.0.0-0.255.255.255
denied-peer-ip=10.0.0.0-10.255.255.255
denied-peer-ip=100.64.0.0-100.127.255.255
denied-peer-ip=127.0.0.0-127.255.255.255
denied-peer-ip=169.254.0.0-169.254.255.255
denied-peer-ip=172.16.0.0-172.31.255.255
denied-peer-ip=192.0.0.0-192.0.0.255
denied-peer-ip=192.168.0.0-192.168.255.255
denied-peer-ip=198.18.0.0-198.19.255.255
denied-peer-ip=224.0.0.0-255.255.255.255
log-file=stdout
simple-log
CONF
chmod 644 "$D/turnserver.conf"

echo "== 3. starting the relay"
docker pull -q $IMAGE
docker rm -f wahy-turn >/dev/null 2>&1 || true
docker run -d --name wahy-turn --restart unless-stopped --network host \
  -v "$D/turnserver.conf:/etc/coturn/turnserver.conf:ro" $IMAGE -c /etc/coturn/turnserver.conf
sleep 4
docker ps --filter name=wahy-turn --format '{{.Names}} {{.Status}}'
docker logs --tail 5 wahy-turn 2>&1 | grep -v "$SECRET" || true

echo "== 4. firewall"
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow $PORT/udp comment 'wahy turn'
  ufw allow $PORT/tcp comment 'wahy turn'
  ufw allow $RELAY_MIN:$RELAY_MAX/udp comment 'wahy turn relay'
else
  echo "ufw is not active on this server; no rule needed here"
fi

echo "== 5. telling Odoo to use the relay"
docker compose exec -T db psql -U odoo -d $DB -v ON_ERROR_STOP=1 -q <<SQL
BEGIN;
DELETE FROM mail_ice_server WHERE uri LIKE '$PUBLIC_IP:$PORT%';
INSERT INTO mail_ice_server (server_type, uri, username, credential, create_uid, write_uid, create_date, write_date) VALUES
 ('stun', '$PUBLIC_IP:$PORT', NULL, NULL, 1, 1, now() at time zone 'utc', now() at time zone 'utc'),
 ('turn', '$PUBLIC_IP:$PORT?transport=udp', 'wahy', '$SECRET', 1, 1, now() at time zone 'utc', now() at time zone 'utc'),
 ('turn', '$PUBLIC_IP:$PORT?transport=tcp', 'wahy', '$SECRET', 1, 1, now() at time zone 'utc', now() at time zone 'utc');
COMMIT;
SQL
docker compose exec -T db psql -U odoo -d $DB -Atc "select server_type, uri from mail_ice_server order by id"

echo "== 6. testing an allocation through the relay"
docker run --rm --network host $IMAGE turnutils_uclient -y -n 2 -m 1 -u wahy -w "$SECRET" $PUBLIC_IP 2>&1 \
  | grep -E "Total|lost|success|error|ERROR|Cannot" | tail -6 || true
echo "== DONE. Backup: $B"
echo "   To undo: docker rm -f wahy-turn; delete the three relay rows in Odoo (Settings > Technical > ICE servers)"
