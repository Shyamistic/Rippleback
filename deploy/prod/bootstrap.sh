#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this bootstrap as root (sudo -i)." >&2
    exit 1
fi

repo_url="${RIPPLEBACK_REPO_URL:-}"
repo_ref="${RIPPLEBACK_REPO_REF:-main}"
install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"

if [[ -z "$repo_url" ]]; then
    echo "Set RIPPLEBACK_REPO_URL to the repository URL before running bootstrap.sh." >&2
    exit 2
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
if ! apt-get install -y ca-certificates curl git docker.io docker-compose-v2; then
    apt-get install -y ca-certificates curl git docker.io docker-compose-plugin
fi
systemctl enable --now docker

if [[ -e "$install_dir" && ! -d "$install_dir/.git" ]]; then
    echo "$install_dir exists but is not a Git checkout; refusing to overwrite it." >&2
    exit 3
fi

if [[ ! -d "$install_dir/.git" ]]; then
    mkdir -p "$(dirname "$install_dir")"
    git clone --branch "$repo_ref" --single-branch "$repo_url" "$install_dir"
else
    echo "Using the existing checkout at $install_dir; update it with deploy/prod/update.sh."
fi

if [[ ! -e "$install_dir/deploy/.env" ]]; then
    install -m 600 "$install_dir/deploy/.env.example" "$install_dir/deploy/.env"
    echo "Created $install_dir/deploy/.env. Fill its required values before starting Rippleback."
fi
chmod 600 "$install_dir/deploy/.env"

install -m 0644 "$install_dir/deploy/prod/rippleback.service" \
    /etc/systemd/system/rippleback.service
systemctl daemon-reload
systemctl enable rippleback.service

cat <<EOF
Bootstrap complete.

1. Edit $install_dir/deploy/.env and set RB_PG_PASSWORD and RB_HOSTNAME.
2. Set RB_OPS_IMAGE to the W29 image when it is available; the checked-in default is the read-only skeleton.
3. Use RB_LETSENCRYPT_STAGING=true for the first real DNS/TLS rehearsal.
4. Start the stack with: systemctl start rippleback.service
5. Inspect it with: systemctl status rippleback.service && docker compose --project-name rippleback-prod --env-file $install_dir/deploy/.env -f $install_dir/deploy/compose.yaml -f $install_dir/deploy/prod/compose.yaml ps
EOF
