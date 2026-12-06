#!/bin/sh
set -eu

mode="${RB_TLS_MODE:-production}"
case "${RB_LETSENCRYPT_STAGING:-false}" in
    true|TRUE|1|yes|YES)
        mode="staging"
        ;;
    false|FALSE|0|no|NO)
        ;;
    *)
        echo "RB_LETSENCRYPT_STAGING must be true or false" >&2
        exit 2
        ;;
esac

case "$mode" in
    production)
        tls_directive="    acme_ca https://acme-v02.api.letsencrypt.org/directory"
        ;;
    staging)
        tls_directive="    acme_ca https://acme-staging-v02.api.letsencrypt.org/directory"
        ;;
    internal)
        tls_directive="    local_certs"
        ;;
    *)
        echo "RB_TLS_MODE must be production, staging, or internal" >&2
        exit 2
        ;;
esac

if [ -n "${RB_TLS_EMAIL:-}" ]; then
    email_directive="    email ${RB_TLS_EMAIL}"
else
    email_directive=""
fi

# A backup hostname shares the site block and gets its own certificate.
if [ -n "${RB_HOSTNAME_BACKUP:-}" ]; then
    backup_host=", ${RB_HOSTNAME_BACKUP}"
else
    backup_host=""
fi
awk -v tls="$tls_directive" -v email="$email_directive" -v backup="$backup_host" '
    index($0, "__TLS_DIRECTIVE__") { if (tls != "") print tls; next }
    index($0, "__EMAIL_DIRECTIVE__") { if (email != "") print email; next }
    index($0, "__BACKUP_HOST__") { sub(/__BACKUP_HOST__/, backup) }
    { print }
' /etc/caddy/Caddyfile.template > /etc/caddy/Caddyfile

exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
