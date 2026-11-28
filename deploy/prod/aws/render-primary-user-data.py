"""Render a self-contained Lightsail user-data script for the W29 skeleton."""

# The generated shell intentionally contains long docker/systemd commands.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import base64
import io
import tarfile
from pathlib import Path

SKELETON_COMPOSE = """networks:
  ops_net:
    internal: true
  public_net: {}

volumes:
  caddy_data:
  caddy_config:

services:
  ops:
    image: rb-ops-skeleton:live
    build:
      context: ./stub-ops
      dockerfile: Dockerfile
    container_name: rb-primary-ops
    networks: [ops_net]
    environment:
      RB_OPS_HOST: 0.0.0.0
      RB_OPS_PORT: 8000
      RB_GLOBAL_LLM_SPEND_CAP: 0
    expose: [\"8000\"]
    healthcheck:
      test: [\"CMD\", \"python\", \"-c\", \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')\"]
      interval: 5s
      timeout: 3s
      retries: 20
    read_only: true
    tmpfs: [/tmp]
    restart: unless-stopped

  caddy:
    image: caddy:2.10-alpine
    container_name: rb-primary-caddy
    depends_on:
      ops:
        condition: service_healthy
    networks: [public_net, ops_net]
    environment:
      RB_HOSTNAME: ${RB_HOSTNAME:?RB_HOSTNAME is not set}
      RB_OPS_PORT: 8000
      RB_TLS_MODE: ${RB_TLS_MODE:-staging}
      RB_LETSENCRYPT_STAGING: ${RB_LETSENCRYPT_STAGING:-true}
      RB_TLS_EMAIL: ${RB_TLS_EMAIL:-}
    ports:
      - \"80:80\"
      - \"443:443\"
    volumes:
      - caddy_data:/data
      - caddy_config:/config
      - ./Caddyfile.template:/etc/caddy/Caddyfile.template:ro
      - ./caddy-entrypoint.sh:/usr/local/bin/rb-caddy-entrypoint.sh:ro
    command: [\"/bin/sh\", \"-c\", \"tr -d '\\\\r' < /usr/local/bin/rb-caddy-entrypoint.sh | /bin/sh\"]
    restart: unless-stopped
"""

USER_DATA_TEMPLATE = r"""#!/usr/bin/env bash
set -Eeuo pipefail

export DEBIAN_FRONTEND=noninteractive
apt-get update
if ! apt-get install -y ca-certificates curl docker.io docker-compose-v2; then
    apt-get install -y ca-certificates curl docker.io docker-compose-plugin
fi
systemctl enable --now docker

install_dir=/opt/rippleback
deploy_dir="$install_dir/deploy"
prod_dir="$deploy_dir/prod"
mkdir -p "$prod_dir/stub-ops"
printf '%s' '__ARCHIVE_B64__' | base64 -d | tar -xzf - -C "$prod_dir"

cat > "$prod_dir/refresh-env.sh" <<'REFRESH'
#!/usr/bin/env bash
set -Eeuo pipefail
metadata_ip=''
for _ in $(seq 1 30); do
    metadata_ip="$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 || true)"
    if [[ "$metadata_ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
        break
    fi
    sleep 2
done
if [[ ! "$metadata_ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
    echo 'Lightsail public IP metadata is not ready' >&2
    exit 1
fi
hostname="rippleback-${metadata_ip//./-}.sslip.io"
tls_mode='staging'
staging='true'
if [[ -f /opt/rippleback/deploy/.tls-production ]]; then
    tls_mode='production'
    staging='false'
fi
cat > /opt/rippleback/deploy/.env <<ENV
RB_HOSTNAME=$hostname
RB_TLS_MODE=$tls_mode
RB_LETSENCRYPT_STAGING=$staging
RB_TLS_EMAIL=
RB_OPS_PORT=8000
RB_GLOBAL_LLM_SPEND_CAP=0
RB_CONTAINER_PREFIX=rb-primary
ENV
chmod 600 /opt/rippleback/deploy/.env
REFRESH
chmod 700 "$prod_dir/refresh-env.sh"

cat > "$prod_dir/promote-staging.sh" <<'PROMOTE'
#!/usr/bin/env bash
set -Eeuo pipefail
marker=/opt/rippleback/deploy/.tls-production
[[ -e "$marker" ]] && exit 0
ip="$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 || true)"
[[ "$ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || exit 0
host="rippleback-${ip//./-}.sslip.io"
resolved="$(getent ahostsv4 "$host" | awk 'NR == 1 { print $1 }')"
[[ "$resolved" == "$ip" ]] || exit 0
curl --fail --silent --show-error --insecure --max-time 10 "https://$host/healthz" >/dev/null || exit 0
touch "$marker"
/opt/rippleback/deploy/prod/refresh-env.sh
docker compose --project-name rippleback-primary --env-file /opt/rippleback/deploy/.env -f /opt/rippleback/deploy/prod/compose.skeleton.yaml up -d --force-recreate caddy
PROMOTE
chmod 700 "$prod_dir/promote-staging.sh"

cat > "$prod_dir/rippleback-primary.service" <<'UNIT'
[Unit]
Description=Rippleback public ops skeleton
Requires=docker.service
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/opt/rippleback/deploy/prod
ExecStartPre=/opt/rippleback/deploy/prod/refresh-env.sh
ExecStart=/usr/bin/docker compose --project-name rippleback-primary --env-file /opt/rippleback/deploy/.env -f /opt/rippleback/deploy/prod/compose.skeleton.yaml up -d --remove-orphans
ExecStop=/usr/bin/docker compose --project-name rippleback-primary --env-file /opt/rippleback/deploy/.env -f /opt/rippleback/deploy/prod/compose.skeleton.yaml down
RemainAfterExit=yes
TimeoutStartSec=0
TimeoutStopSec=120

[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/systemd/system/rippleback-promote-tls.service <<'UNIT'
[Unit]
Description=Promote Rippleback from ACME staging after DNS health passes
After=rippleback-primary.service

[Service]
Type=oneshot
ExecStart=/opt/rippleback/deploy/prod/promote-staging.sh
UNIT

cat > /etc/systemd/system/rippleback-promote-tls.timer <<'UNIT'
[Unit]
Description=Retry Rippleback ACME production promotion

[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
Unit=rippleback-promote-tls.service

[Install]
WantedBy=timers.target
UNIT

cat > "$prod_dir/compose.skeleton.yaml" <<'COMPOSE'
__SKELETON_COMPOSE__
COMPOSE

systemctl daemon-reload
systemctl enable --now rippleback-primary.service
systemctl enable --now rippleback-promote-tls.timer
"""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def archive_payload(root: Path) -> bytes:
    files = {
        "Caddyfile.template": root / "deploy/prod/Caddyfile.template",
        "caddy-entrypoint.sh": root / "deploy/prod/caddy-entrypoint.sh",
        "stub-ops/Dockerfile": root / "deploy/prod/stub-ops/Dockerfile",
        "stub-ops/stub_ops.py": root / "deploy/prod/stub-ops/stub_ops.py",
    }
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for archive_name, source in files.items():
            data = source.read_bytes()
            info = tarfile.TarInfo(archive_name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def render(root: Path) -> str:
    encoded = base64.b64encode(archive_payload(root)).decode("ascii")
    rendered = USER_DATA_TEMPLATE.replace("__ARCHIVE_B64__", encoded)
    return rendered.replace("__SKELETON_COMPOSE__", SKELETON_COMPOSE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="Write user-data to this path instead of stdout"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    content = render(repository_root())
    if args.output is None:
        print(content, end="")
    else:
        args.output.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
