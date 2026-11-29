#!/usr/bin/env bash
# Runs on the Lightsail VM as root, after ssh-deploy.ps1 copied the repository archive to
# /tmp/rippleback-src.tar.gz. Idempotent: it keeps an existing deploy/.env and Caddy volumes.
# No AWS credential is used or stored here.
set -Eeuo pipefail
archive=/tmp/rippleback-src.tar.gz
root=/opt/rippleback
export DEBIAN_FRONTEND=noninteractive
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    apt-get update
    apt-get install -y ca-certificates curl openssl
    if ! apt-get install -y docker.io docker-compose-v2; then
        apt-get install -y docker.io docker-compose-plugin
    fi
fi
systemctl enable --now docker
mkdir -p "$root"
env_backup=""
if [[ -f "$root/deploy/.env" ]]; then
    env_backup="$(mktemp)"
    cp -p "$root/deploy/.env" "$env_backup"
fi
tar -xzf "$archive" -C "$root"
rm -f "$archive"
if [[ -n "$env_backup" ]]; then
    install -m 600 "$env_backup" "$root/deploy/.env"
    rm -f "$env_backup"
else
    imds_token="$(curl -fsS --max-time 5 -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token)"
    ip="$(curl -fsS --max-time 5 -H "X-aws-ec2-metadata-token: $imds_token" http://169.254.169.254/latest/meta-data/public-ipv4)"
    hostname="rippleback-${ip//./-}.sslip.io"
    umask 077
    cat > "$root/deploy/.env" <<ENV
RB_PG_PASSWORD=$(openssl rand -hex 32)
RB_CONTROL_TOKEN=$(openssl rand -hex 32)
RB_HOSTNAME=$hostname
RB_CONTAINER_PREFIX=rb-primary
RB_CADDY_BIND_IP=0.0.0.0
RB_CADDY_HTTP_PORT=80
RB_CADDY_HTTPS_PORT=443
RB_TLS_MODE=staging
RB_LETSENCRYPT_STAGING=true
RB_TLS_EMAIL=
RB_OPS_IMAGE=rb-ops:local
RB_OPS_PORT=8000
RB_OPS_ALLOWED_HOSTS=*
RB_OPS_BACKEND=simulation
RB_GATEWAY_CONTROL_URL=http://gateway-control:8081
RB_OPS_DISABLED_TOOLS=
RB_GLOBAL_LLM_SPEND_CAP=0
RB_GLOBAL_LLM_SPEND_CURRENCY=USD
RB_OPS_SLICE_INTERVAL_S=20
RB_OPS_LOG_LEVEL=INFO
ENV
fi
# R5a: an .env written by an earlier install names the plain slice; the repair tools need this one.
sed -i 's/^RB_OPS_BACKEND=slice$/RB_OPS_BACKEND=simulation/' "$root/deploy/.env"
chmod 600 "$root/deploy/.env"
sed -i 's/\r$//' "$root"/deploy/prod/*.sh
cat > "$root/deploy/prod/promote-staging.sh" <<'PROMOTE'
#!/usr/bin/env bash
# Switch Caddy from Let's Encrypt staging to production once HTTPS answers with the staging cert.
set -Eeuo pipefail
marker=/opt/rippleback/deploy/.tls-production
[[ -e "$marker" ]] && exit 0
host="$(sed -n 's/^RB_HOSTNAME=//p' /opt/rippleback/deploy/.env | head -n1)"
curl --fail --silent --show-error --insecure --max-time 10 "https://$host/healthz" >/dev/null || exit 0
sed -i 's/^RB_TLS_MODE=.*/RB_TLS_MODE=production/; s/^RB_LETSENCRYPT_STAGING=.*/RB_LETSENCRYPT_STAGING=false/' /opt/rippleback/deploy/.env
touch "$marker"
docker compose --project-name rippleback-prod --env-file /opt/rippleback/deploy/.env \
    -f /opt/rippleback/deploy/compose.yaml -f /opt/rippleback/deploy/prod/compose.yaml \
    up -d --force-recreate caddy
PROMOTE
chmod 700 "$root/deploy/prod/promote-staging.sh"
install -m 644 "$root/deploy/prod/rippleback.service" /etc/systemd/system/rippleback.service
cat > /etc/systemd/system/rippleback-promote-tls.service <<'UNIT'
[Unit]
Description=Promote Rippleback from ACME staging after health passes
After=rippleback.service
[Service]
Type=oneshot
ExecStart=/opt/rippleback/deploy/prod/promote-staging.sh
UNIT
cat > /etc/systemd/system/rippleback-promote-tls.timer <<'UNIT'
[Unit]
Description=Retry Rippleback ACME production promotion
[Timer]
OnBootSec=2min
OnUnitActiveSec=2min
Unit=rippleback-promote-tls.service
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable rippleback.service rippleback-promote-tls.timer
systemctl restart rippleback.service
systemctl enable --now rippleback-promote-tls.timer
echo "install-vm: done"
