#!/usr/bin/env bash
set -Eeuo pipefail

: "${AWS_REGION:?Set AWS_REGION.}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-standby}"
static_ip_name="${LIGHTSAIL_STATIC_IP_NAME:-rippleback-standby-ip}"

aws lightsail get-instance --instance-name "$instance_name" --region "$AWS_REGION"
aws lightsail get-static-ip --static-ip-name "$static_ip_name" --region "$AWS_REGION"
