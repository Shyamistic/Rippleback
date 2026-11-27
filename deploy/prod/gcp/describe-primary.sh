#!/usr/bin/env bash
set -Eeuo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID.}"
: "${GCP_REGION:?Set GCP_REGION.}"
zone="${GCP_ZONE:-${GCP_REGION}-a}"
instance_name="${GCP_INSTANCE_NAME:-rippleback-primary}"
address_name="${GCP_ADDRESS_NAME:-rippleback-primary-ip}"
firewall_name="${GCP_FIREWALL_NAME:-rippleback-public-https}"

# Every command names its project explicitly. This script never changes gcloud's
# active account or project.
gcloud compute instances describe "$instance_name" \
    --zone "$zone" \
    --project "$GCP_PROJECT_ID" \
    --format='yaml(name,zone,machineType,status,networkInterfaces[0].networkIP,networkInterfaces[0].accessConfigs[0].natIP,tags.items)'
gcloud compute addresses describe "$address_name" \
    --region "$GCP_REGION" \
    --project "$GCP_PROJECT_ID" \
    --format='yaml(name,address,status,users)'
gcloud compute firewall-rules describe "$firewall_name" \
    --project "$GCP_PROJECT_ID" \
    --format='yaml(name,direction,allowed,sourceRanges,targetTags,disabled)'
