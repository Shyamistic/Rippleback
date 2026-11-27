#!/usr/bin/env bash
set -Eeuo pipefail

install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
compose=(docker compose --project-name rippleback-prod --env-file "$install_dir/deploy/.env" -f "$install_dir/deploy/compose.yaml" -f "$install_dir/deploy/prod/compose.yaml")

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this teardown as root (sudo -i)." >&2
    exit 1
fi
if [[ "${CONFIRM_TEARDOWN:-}" != "YES" ]]; then
    echo "Set CONFIRM_TEARDOWN=YES to remove the Rippleback containers." >&2
    exit 2
fi

systemctl disable --now rippleback.service || true
if [[ "${CONFIRM_DESTROY_DATA:-}" == "YES" ]]; then
    "${compose[@]}" down --volumes
else
    "${compose[@]}" down
fi
