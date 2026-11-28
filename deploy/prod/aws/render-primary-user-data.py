"""Render a two-stage Lightsail bootstrap for the merged W29 source tree."""

# The generated shell contains long docker and systemd commands.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import base64
import io
import tarfile
from pathlib import Path

UPLOAD_SERVER = r"""#!/usr/bin/env python3
import http.server
import os
import pathlib
import subprocess
import threading

TOKEN = "__UPLOAD_TOKEN__"
ARCHIVE = pathlib.Path("/opt/rippleback/w29-source.tar.gz")
INSTALL = pathlib.Path("/opt/rippleback/install-after-upload.sh")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/upload" or self.headers.get("X-Upload-Token") != TOKEN:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 4 * 1024 * 1024:
                raise ValueError("invalid upload length")
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("incomplete upload")
            temporary = ARCHIVE.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(ARCHIVE)
        except (OSError, ValueError) as error:
            self.send_error(400, str(error))
            return
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()
        threading.Timer(1.0, start_install).start()

    def do_GET(self) -> None:
        self.send_error(404)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def start_install() -> None:
    subprocess.Popen([str(INSTALL)], start_new_session=True)


server = http.server.ThreadingHTTPServer(("0.0.0.0", 80), Handler)
server.serve_forever()
"""

INSTALL_SCRIPT = r"""#!/usr/bin/env bash
set -Eeuo pipefail

kill "$(cat /run/rippleback-upload.pid 2>/dev/null || true)" 2>/dev/null || true
export DEBIAN_FRONTEND=noninteractive
apt-get update
if ! apt-get install -y ca-certificates curl openssl docker.io docker-compose-v2; then
    apt-get install -y ca-certificates curl openssl docker.io docker-compose-plugin
fi
systemctl enable --now docker
mkdir -p /opt/rippleback
tar -xzf /opt/rippleback/w29-source.tar.gz -C /opt/rippleback

ip="$(curl -fsS --max-time 5 http://169.254.169.254/latest/meta-data/public-ipv4)"
hostname="rippleback-${ip//./-}.sslip.io"
pg_password="$(openssl rand -hex 32)"
cat > /opt/rippleback/deploy/.env <<ENV
RB_PG_PASSWORD=$pg_password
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
RB_OPS_BACKEND=slice
RB_GATEWAY_CONTROL_URL=http://gateway:8080
RB_OPS_DISABLED_TOOLS=
RB_GLOBAL_LLM_SPEND_CAP=0
RB_GLOBAL_LLM_SPEND_CURRENCY=USD
RB_OPS_SLICE_INTERVAL_S=20
RB_OPS_LOG_LEVEL=INFO
ENV
chmod 600 /opt/rippleback/deploy/.env

cat > /opt/rippleback/deploy/prod/promote-staging.sh <<'PROMOTE'
#!/usr/bin/env bash
set -Eeuo pipefail
marker=/opt/rippleback/deploy/.tls-production
[[ -e "$marker" ]] && exit 0
host="$(sed -n 's/^RB_HOSTNAME=//p' /opt/rippleback/deploy/.env | head -n1)"
curl --fail --silent --show-error --insecure --max-time 10 "https://$host/healthz" >/dev/null || exit 0
sed -i 's/^RB_TLS_MODE=.*/RB_TLS_MODE=production/; s/^RB_LETSENCRYPT_STAGING=.*/RB_LETSENCRYPT_STAGING=false/' /opt/rippleback/deploy/.env
touch "$marker"
docker compose --project-name rippleback-prod --env-file /opt/rippleback/deploy/.env -f /opt/rippleback/deploy/compose.yaml -f /opt/rippleback/deploy/prod/compose.yaml up -d --force-recreate caddy
PROMOTE
chmod 700 /opt/rippleback/deploy/prod/promote-staging.sh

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
OnBootSec=5min
OnUnitActiveSec=5min
Unit=rippleback-promote-tls.service

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now rippleback.service
systemctl enable --now rippleback-promote-tls.timer
rm -f /opt/rippleback/w29-source.tar.gz /opt/rippleback/rippleback-upload-server.py /opt/rippleback/install-after-upload.sh
"""

USER_DATA_TEMPLATE = r"""#!/usr/bin/env bash
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3
mkdir -p /opt/rippleback
cat > /opt/rippleback/rippleback-upload-server.py <<'PY'
__UPLOAD_SERVER__
PY
cat > /opt/rippleback/install-after-upload.sh <<'INSTALL'
__INSTALL_SCRIPT__
INSTALL
chmod 700 /opt/rippleback/install-after-upload.sh
nohup python3 /opt/rippleback/rippleback-upload-server.py >/var/log/rippleback-upload.log 2>&1 &
echo $! > /run/rippleback-upload.pid
"""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def archive_payload(root: Path) -> bytes:
    files: list[Path] = [
        root / "pyproject.toml",
        root / "README.md",
        root / "deploy/compose.yaml",
        root / "deploy/bank.Dockerfile",
        root / "deploy/ops.Dockerfile",
        root / "deploy/.env.example",
        root / "deploy/prod/compose.yaml",
        root / "deploy/prod/Caddyfile.template",
        root / "deploy/prod/caddy-entrypoint.sh",
        root / "deploy/prod/rippleback.service",
    ]
    files.extend(path for path in (root / "rippleback").rglob("*") if path.is_file())
    files.extend(path for path in (root / "agents").rglob("*") if path.is_file())
    files.append(root / "harness/__init__.py")
    files.extend(path for path in (root / "harness/generators").rglob("*") if path.is_file())

    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for source in files:
            relative = source.relative_to(root).as_posix()
            data = source.read_bytes()
            info = tarfile.TarInfo(relative)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def render(root: Path, token: str) -> str:
    encoded = base64.b64encode(archive_payload(root)).decode("ascii")
    upload_server = UPLOAD_SERVER.replace("__UPLOAD_TOKEN__", token)
    content = USER_DATA_TEMPLATE.replace("__UPLOAD_SERVER__", upload_server)
    content = content.replace("__INSTALL_SCRIPT__", INSTALL_SCRIPT)
    return content + "\n# source archive size: " + str(len(encoded)) + " base64 bytes\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upload-token", required=True, help="One-time upload token")
    parser.add_argument(
        "--output", type=Path, help="Write user-data to this path instead of stdout"
    )
    parser.add_argument(
        "--archive-output", type=Path, help="Write the compressed W29 source archive"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = repository_root()
    content = render(root, args.upload_token)
    if args.archive_output is not None:
        args.archive_output.write_bytes(archive_payload(root))
    if args.output is None:
        print(content, end="")
    else:
        args.output.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
