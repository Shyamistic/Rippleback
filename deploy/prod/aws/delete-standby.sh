#!/usr/bin/env bash
set -Eeuo pipefail

: "${AWS_REGION:?Set AWS_REGION.}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-standby}"
static_ip_name="${LIGHTSAIL_STATIC_IP_NAME:-rippleback-standby-ip}"

if [[ "${CONFIRM_LIGHTSAIL_DELETE:-}" != "YES" ]]; then
    echo "Set CONFIRM_LIGHTSAIL_DELETE=YES to delete the standby and release its static IP." >&2
    exit 2
fi
aws lightsail delete-instance --instance-name "$instance_name" --region "$AWS_REGION"
aws lightsail release-static-ip --static-ip-name "$static_ip_name" --region "$AWS_REGION"
