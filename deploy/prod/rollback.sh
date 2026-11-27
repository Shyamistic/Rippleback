#!/usr/bin/env bash
set -Eeuo pipefail

install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
ref="${RIPPLEBACK_ROLLBACK_REF:-}"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this rollback as root (sudo -i)." >&2
    exit 1
fi
if [[ -z "$ref" ]]; then
    echo "Set RIPPLEBACK_ROLLBACK_REF to a known commit before rolling back." >&2
    exit 2
fi

if [[ -n "$(git -C "$install_dir" status --porcelain)" ]]; then
    echo "The checkout has local changes; refusing to roll back it." >&2
    exit 3
fi
git -C "$install_dir" checkout --detach "$ref"
systemctl restart rippleback.service
