#!/usr/bin/env bash
set -Eeuo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID.}"
: "${GCP_REGION:?Set GCP_REGION.}"
zone="${GCP_ZONE:-${GCP_REGION}-a}"
instance_name="${GCP_INSTANCE_NAME:-rippleback-primary}"
address_name="${GCP_ADDRESS_NAME:-rippleback-primary-ip}"
firewall_name="${GCP_FIREWALL_NAME:-rippleback-public-https}"

if [[ "${CONFIRM_GCP_DELETE:-}" != "YES" ]]; then
    echo "Set CONFIRM_GCP_DELETE=YES to delete the primary VM, firewall and static IP." >&2
    exit 2
fi

gcloud compute instances delete "$instance_name" --zone "$zone" --project "$GCP_PROJECT_ID"
gcloud compute firewall-rules delete "$firewall_name" --project "$GCP_PROJECT_ID"
gcloud compute addresses delete "$address_name" --region "$GCP_REGION" --project "$GCP_PROJECT_ID"
