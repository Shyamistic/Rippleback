#!/usr/bin/env bash
set -Eeuo pipefail

region="${AWS_REGION:-ap-south-1}"
profile="${AWS_PROFILE:-rippleback}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-primary}"
static_ip_name="${LIGHTSAIL_STATIC_IP_NAME:-rippleback-primary-ip}"

if [[ "$region" != "ap-south-1" || "$profile" != "rippleback" ]]; then
    echo "This script is restricted to profile rippleback in ap-south-1." >&2
    exit 2
fi
case "$instance_name:$static_ip_name" in
    rippleback-*:rippleback-*) ;;
    *) echo "Resource names must start with rippleback-." >&2; exit 3 ;;
esac

aws_lightsail() {
    AWS_PAGER="" aws lightsail "$@" \
        --profile "$profile" \
        --region "$region" \
        --cli-read-timeout "${AWS_CLI_READ_TIMEOUT:-30}" \
        --cli-connect-timeout "${AWS_CLI_CONNECT_TIMEOUT:-10}"
}

aws_lightsail get-instance --instance-name "$instance_name"
aws_lightsail get-static-ip --static-ip-name "$static_ip_name"
