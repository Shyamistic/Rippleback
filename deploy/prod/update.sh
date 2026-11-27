#!/usr/bin/env bash
set -Eeuo pipefail

install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
ref="${RIPPLEBACK_REPO_REF:-main}"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this update as root (sudo -i)." >&2
    exit 1
fi

git -C "$install_dir" fetch --prune origin "$ref"
if [[ -n "$(git -C "$install_dir" status --porcelain)" ]]; then
    echo "The checkout has local changes; refusing to update it." >&2
    exit 2
fi
git -C "$install_dir" checkout --detach "origin/$ref"

systemctl restart rippleback.service
