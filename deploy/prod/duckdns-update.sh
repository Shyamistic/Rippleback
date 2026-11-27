#!/usr/bin/env bash
set -Eeuo pipefail

: "${DUCKDNS_DOMAIN:?Set DUCKDNS_DOMAIN to the registered subdomain, without secrets.}"
: "${DUCKDNS_TOKEN:?Set DUCKDNS_TOKEN outside the repository.}"

domain="${DUCKDNS_DOMAIN%.duckdns.org}"
if [[ ! "$domain" =~ ^[A-Za-z0-9-]+$ ]]; then
    echo "DUCKDNS_DOMAIN must be one DuckDNS subdomain, such as rippleback." >&2
    exit 2
fi

args=(
    --get
    --data-urlencode "domains=$domain"
    --data-urlencode "token=$DUCKDNS_TOKEN"
)
if [[ -n "${DUCKDNS_IP:-}" ]]; then
    args+=(--data-urlencode "ip=$DUCKDNS_IP")
fi

response="$(curl --fail --silent --show-error "${args[@]}" https://www.duckdns.org/update)"
if [[ "$response" != "OK" ]]; then
    echo "DuckDNS rejected the update." >&2
    exit 3
fi
printf 'DuckDNS updated for %s.duckdns.org\n' "$domain"
