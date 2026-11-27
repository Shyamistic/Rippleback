#!/usr/bin/env bash
set -Eeuo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID to the project with hackathon credits.}"
: "${GCP_REGION:?Set GCP_REGION, for example us-central1.}"
: "${GCP_REPO_URL:?Set GCP_REPO_URL to the shared Rippleback repository URL.}"

zone="${GCP_ZONE:-${GCP_REGION}-a}"
machine_type="${GCP_MACHINE_TYPE:-e2-small}"
instance_name="${GCP_INSTANCE_NAME:-rippleback-primary}"
address_name="${GCP_ADDRESS_NAME:-rippleback-primary-ip}"
firewall_name="${GCP_FIREWALL_NAME:-rippleback-public-https}"
network="${GCP_NETWORK:-default}"
network_tag="${GCP_NETWORK_TAG:-rippleback-public}"
repo_ref="${GCP_REPO_REF:-main}"
install_dir="${RIPPLEBACK_INSTALL_DIR:-/opt/rippleback}"
bootstrap="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bootstrap.sh"

case "$machine_type" in
    e2-small)
        monthly_note='about US$13/month before disk and egress; use for the four-agent slice'
        ;;
    e2-medium)
        monthly_note='about US$27/month before disk and egress; use for the eight-agent network'
        ;;
    *)
        echo "GCP_MACHINE_TYPE must be e2-small or e2-medium." >&2
        exit 2
        ;;
esac

if [[ "${CONFIRM_GCP_CREATE:-}" != "YES" ]]; then
    echo "Set CONFIRM_GCP_CREATE=YES after confirming project, region, VM size and cost." >&2
    exit 3
fi

if gcloud compute instances describe "$instance_name" --zone "$zone" --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    echo "Instance $instance_name already exists; refusing to replace it." >&2
    exit 4
fi
if gcloud compute firewall-rules describe "$firewall_name" --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    echo "Firewall $firewall_name already exists; inspect it before reusing it." >&2
    exit 5
fi

startup_payload="$(mktemp)"
trap 'rm -f "$startup_payload"' EXIT
{
    printf '#!/usr/bin/env bash\n'
    printf 'export RIPPLEBACK_REPO_URL=%q\n' "$GCP_REPO_URL"
    printf 'export RIPPLEBACK_REPO_REF=%q\n' "$repo_ref"
    printf 'export RIPPLEBACK_INSTALL_DIR=%q\n' "$install_dir"
    cat "$bootstrap"
} > "$startup_payload"

echo "Creating $instance_name in $GCP_PROJECT_ID/$zone ($machine_type, $monthly_note)."
gcloud compute addresses create "$address_name" \
    --region "$GCP_REGION" \
    --project "$GCP_PROJECT_ID"

gcloud compute firewall-rules create "$firewall_name" \
    --project "$GCP_PROJECT_ID" \
    --network "$network" \
    --direction INGRESS \
    --priority 1000 \
    --action ALLOW \
    --rules tcp:80,tcp:443 \
    --source-ranges 0.0.0.0/0 \
    --target-tags "$network_tag"

gcloud compute instances create "$instance_name" \
    --project "$GCP_PROJECT_ID" \
    --zone "$zone" \
    --machine-type "$machine_type" \
    --network "$network" \
    --address "$address_name" \
    --tags "$network_tag" \
    --image-family ubuntu-2404-lts \
    --image-project ubuntu-os-cloud \
    --boot-disk-size 30GB \
    --boot-disk-type pd-balanced \
    --metadata-from-file "startup-script=$startup_payload"

gcloud compute instances describe "$instance_name" \
    --zone "$zone" \
    --project "$GCP_PROJECT_ID" \
    --format='table(name,networkInterfaces[0].networkIP,networkInterfaces[0].accessConfigs[0].natIP,status)'
