#!/usr/bin/env bash
set -Eeuo pipefail

: "${AWS_REGION:?Set AWS_REGION.}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-standby}"
snapshot_name="${LIGHTSAIL_SNAPSHOT_NAME:-${instance_name}-$(date -u +%Y%m%d%H%M%S)}"

if [[ "${CONFIRM_LIGHTSAIL_SNAPSHOT:-}" != "YES" ]]; then
    echo "Set CONFIRM_LIGHTSAIL_SNAPSHOT=YES to create a standby snapshot." >&2
    exit 2
fi
aws lightsail create-instance-snapshot \
    --instance-name "$instance_name" \
    --instance-snapshot-name "$snapshot_name" \
    --region "$AWS_REGION"
