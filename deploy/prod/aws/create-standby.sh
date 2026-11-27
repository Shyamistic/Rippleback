#!/usr/bin/env bash
set -Eeuo pipefail

: "${AWS_REGION:?Set AWS_REGION, for example ap-south-1.}"
: "${AWS_REPO_URL:?Set AWS_REPO_URL to the shared Rippleback repository URL.}"

instance_name="${LIGHTSAIL_INSTANCE_NAME:-rippleback-standby}"
static_ip_name="${LIGHTSAIL_STATIC_IP_NAME:-rippleback-standby-ip}"
zone="${LIGHTSAIL_ZONE:-${AWS_REGION}a}"
bundle_id="${LIGHTSAIL_BUNDLE_ID:-small_2_0}"
blueprint_id="${LIGHTSAIL_BLUEPRINT_ID:-ubuntu_24_04}"
repo_ref="${AWS_REPO_REF:-main}"
install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
bootstrap="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bootstrap.sh"

case "$bundle_id" in
    small_2_0)
        monthly_note='US$12/month before snapshots and transfer; 2 GB standby'
        ;;
    medium_2_0)
        monthly_note='US$24/month before snapshots and transfer; 4 GB standby'
        ;;
    *)
        echo "LIGHTSAIL_BUNDLE_ID must be small_2_0 or medium_2_0." >&2
        exit 2
        ;;
esac

if [[ "${CONFIRM_LIGHTSAIL_CREATE:-}" != "YES" ]]; then
    echo "Set CONFIRM_LIGHTSAIL_CREATE=YES after confirming the standby cost and region." >&2
    exit 3
fi
if aws lightsail get-instance --instance-name "$instance_name" --region "$AWS_REGION" >/dev/null 2>&1; then
    echo "Lightsail instance $instance_name already exists; refusing to replace it." >&2
    exit 4
fi

startup_payload="$(mktemp)"
trap 'rm -f "$startup_payload"' EXIT
{
    printf '#!/usr/bin/env bash\n'
    printf 'export RIPPLEBACK_REPO_URL=%q\n' "$AWS_REPO_URL"
    printf 'export RIPPLEBACK_REPO_REF=%q\n' "$repo_ref"
    printf 'export RIPPLEBACK_INSTALL_DIR=%q\n' "$install_dir"
    cat "$bootstrap"
} > "$startup_payload"

echo "Creating $instance_name in $AWS_REGION/$zone ($bundle_id, $monthly_note)."
aws lightsail create-instances \
    --instance-names "$instance_name" \
    --availability-zone "$zone" \
    --blueprint-id "$blueprint_id" \
    --bundle-id "$bundle_id" \
    --user-data "file://$startup_payload" \
    --region "$AWS_REGION"

aws lightsail create-static-ip \
    --static-ip-name "$static_ip_name" \
    --region "$AWS_REGION"
aws lightsail attach-static-ip \
    --static-ip-name "$static_ip_name" \
    --instance-name "$instance_name" \
    --region "$AWS_REGION"

# Start from a closed public firewall, then permit the two public TLS endpoints only.
aws lightsail close-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=0,toPort=65535,protocol=all,cidrs=0.0.0.0/0 \
    --region "$AWS_REGION"
aws lightsail open-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=80,toPort=80,protocol=tcp,cidrs=0.0.0.0/0 \
    --region "$AWS_REGION"
aws lightsail open-instance-public-ports \
    --instance-name "$instance_name" \
    --port-info fromPort=443,toPort=443,protocol=tcp,cidrs=0.0.0.0/0 \
    --region "$AWS_REGION"

aws lightsail get-static-ip \
    --static-ip-name "$static_ip_name" \
    --region "$AWS_REGION" \
    --query 'staticIp.ipAddress' \
    --output text
