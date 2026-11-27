#!/usr/bin/env bash
set -Eeuo pipefail

install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
compose=(docker compose --project-name rippleback-prod --env-file "$install_dir/deploy/.env" -f "$install_dir/deploy/compose.yaml" -f "$install_dir/deploy/prod/compose.yaml")

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this reset as root (sudo -i)." >&2
    exit 1
fi

cat <<'EOF'
This infrastructure reset recreates containers but keeps the Postgres and Caddy volumes.
Use the reset_demo_data MCP tool for a known-state application reset.
EOF
"${compose[@]}" up -d --force-recreate --remove-orphans
