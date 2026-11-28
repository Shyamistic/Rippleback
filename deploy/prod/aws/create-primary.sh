#!/usr/bin/env bash
set -Eeuo pipefail

region="${AWS_REGION:-ap-south-1}"
profile="${AWS_PROFILE:-rippleback}"
instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-primary}"
static_ip_name="${LIGHTSAIL_STATIC_IP_NAME:-rippleback-primary-ip}"
key_pair_name="${LIGHTSAIL_KEY_PAIR_NAME:-rippleback-primary-key}"
zone="${LIGHTSAIL_ZONE:-ap-south-1a}"
bundle_id="${LIGHTSAIL_BUNDLE_ID:-medium_2_1}"
user_data_file="${AWS_USER_DATA_FILE:-}"
ssh_cidr="${LIGHTSAIL_SSH_CIDR:-}"

if [[ "$region" != "ap-south-1" || "$profile" != "rippleback" ]]; then
    echo "This script is restricted to profile rippleback in ap-south-1." >&2
    exit 2
fi
if [[ "$instance_name" != rippleback-* || "$static_ip_name" != rippleback-* || "$key_pair_name" != rippleback-* ]]; then
    echo "Resource names must start with rippleback-." >&2
    exit 3
fi
if [[ "$bundle_id" != medium_2_1 ]]; then
    echo "This primary deployment requires the 4 GB Lightsail bundle medium_2_1." >&2
    exit 4
fi
if [[ -z "$user_data_file" || ! -f "$user_data_file" ]]; then
    echo "Set AWS_USER_DATA_FILE to the rendered skeleton user-data script." >&2
    exit 5
fi
if [[ ! "$ssh_cidr" =~ ^[0-9]+(\.[0-9]+){3}/32$ ]]; then
    echo "Set LIGHTSAIL_SSH_CIDR to this machine's current public IPv4 address with /32." >&2
    exit 6
fi
if [[ "${CONFIRM_LIGHTSAIL_PRIMARY_CREATE:-}" != "YES" ]]; then
    echo "Set CONFIRM_LIGHTSAIL_PRIMARY_CREATE=YES after confirming the $24/month primary." >&2
    exit 7
fi

aws_lightsail() {
    AWS_PAGER="" aws lightsail "$@" \
        --profile "$profile" \
        --region "$region" \
        --cli-read-timeout "${AWS_CLI_READ_TIMEOUT:-30}" \
        --cli-connect-timeout "${AWS_CLI_CONNECT_TIMEOUT:-10}"
}

if aws_lightsail get-instance --instance-name "$instance_name" >/dev/null 2>&1; then
    echo "Instance $instance_name already exists; refusing to modify it." >&2
    exit 8
fi
if aws_lightsail get-static-ip --static-ip-name "$static_ip_name" >/dev/null 2>&1; then
    echo "Static IP $static_ip_name already exists; refusing to modify it." >&2
    exit 9
fi
if ! aws_lightsail get-key-pair --key-pair-name "$key_pair_name" >/dev/null 2>&1; then
    echo "Import the local public key as $key_pair_name before creating the primary." >&2
    exit 10
fi

user_data="$(cat "$user_data_file")"
aws_lightsail create-instances \
    --instance-names "$instance_name" \
    --availability-zone "$zone" \
    --blueprint-id ubuntu_24_04 \
    --bundle-id "$bundle_id" \
    --key-pair-name "$key_pair_name" \
    --user-data "$user_data" \
    --cli-binary-format raw-in-base64-out

for _ in $(seq 1 60); do
    state="$(aws_lightsail get-instance --instance-name "$instance_name" --query 'instance.state.name' --output text 2>/dev/null || true)"
    [[ "$state" == "running" ]] && break
    sleep 5
done
if [[ "${state:-}" != "running" ]]; then
    echo "Lightsail instance did not reach running state in five minutes." >&2
    exit 10
fi

aws_lightsail allocate-static-ip --static-ip-name "$static_ip_name"
aws_lightsail attach-static-ip \
    --static-ip-name "$static_ip_name" \
    --instance-name "$instance_name"

# Replace the default public rule set with the exact approved ingress rules. Lightsail may not
# have a single all-ports rule on a fresh instance, so close that optional rule and port 22 explicitly.
aws_lightsail close-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=0,toPort=65535,protocol=all,cidrs=0.0.0.0/0 || true
aws_lightsail close-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=22,toPort=22,protocol=tcp,cidrs=0.0.0.0/0 || true
aws_lightsail open-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=80,toPort=80,protocol=tcp,cidrs=0.0.0.0/0
aws_lightsail open-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=443,toPort=443,protocol=tcp,cidrs=0.0.0.0/0
aws_lightsail open-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=22,toPort=22,protocol=tcp,cidrs="$ssh_cidr"
aws_lightsail close-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=22,toPort=22,protocol=tcp,ipv6Cidrs=::/0 || true

ip="$(aws_lightsail get-static-ip --static-ip-name "$static_ip_name" --query 'staticIp.ipAddress' --output text)"
printf 'instance=%s\nstatic_ip_name=%s\nstatic_ip=%s\nhostname=rippleback-%s.sslip.io\n' \
    "$instance_name" "$static_ip_name" "$ip" "${ip//./-}"
