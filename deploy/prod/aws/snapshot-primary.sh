#!/usr/bin/env bash
set -Eeuo pipefail

region="${AWS_REGION:-ap-south-1}"
profile="${AWS_PROFILE:-rippleback}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-primary}"
snapshot_name="${LIGHTSAIL_SNAPSHOT_NAME:-rippleback-primary-snapshot-$(date -u +%Y%m%d%H%M%S)}"

if [[ "$region" != "ap-south-1" || "$profile" != "rippleback" ]]; then
    echo "This script is restricted to profile rippleback in ap-south-1." >&2
    exit 2
fi
if [[ "$instance_name" != rippleback-* || "$snapshot_name" != rippleback-* ]]; then
    echo "Snapshot names must start with rippleback-." >&2
    exit 3
fi
if [[ "${CONFIRM_LIGHTSAIL_PRIMARY_SNAPSHOT:-}" != "YES" ]]; then
    echo "Set CONFIRM_LIGHTSAIL_PRIMARY_SNAPSHOT=YES to create the named primary snapshot." >&2
    exit 4
fi

AWS_PAGER="" aws lightsail create-instance-snapshot \
    --profile "$profile" \
    --region "$region" \
    --cli-read-timeout "${AWS_CLI_READ_TIMEOUT:-30}" \
    --cli-connect-timeout "${AWS_CLI_CONNECT_TIMEOUT:-10}" \
    --instance-name "$instance_name" \
    --instance-snapshot-name "$snapshot_name"
