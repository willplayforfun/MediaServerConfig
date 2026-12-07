#!/bin/bash
# env-generate.sh
# Non-interactive .env generator — the scripted counterpart to env-setup.sh.
#
# All inputs are read from environment variables so secrets never appear in
# the process list. Call this from Ansible, CI, or any non-interactive context.
#
# Required vars:
#   CERTBOT_EMAIL     email for Let's Encrypt notifications
#   DNS_PROVIDER      DNS/DDNS provider: none | noip | cloudflare
#   DOMAIN            full public FQDN (e.g. myserver.ddns.net, home.example.com)
#   WUD_AUTH_ADMIN_PASSWORD  What's Up Docker admin password
#   COMPOSE_PROFILES  comma-separated list of enabled service profiles
#                     (empty = only infrastructure; a warning is printed)
#                     include the DNS provider profile (noip or cloudflare) here.
#                     Only one display app (tv, kodi) can run; if both are
#                     listed, kodi is dropped with a warning.
#
# Provider-specific required vars:
#   DNS_PROVIDER=noip:        NOIP_USERNAME, NOIP_PASSWORD
#   DNS_PROVIDER=cloudflare:  CF_API_TOKEN
#
# Optional vars (auto-detected or defaulted when absent/empty):
#   LOCAL_IP                      server LAN IP; auto-detected if empty
#   TZ                            timezone; the server's own if empty
#   WUD_AUTH_ADMIN_USER           What's Up Docker admin user (default: admin)
#   DNS1                          upstream DNS 1  (default: 1.1.1.1)
#   DNS2                          upstream DNS 2  (default: 8.8.8.8)
#   INTERNAL_DNS_ADAPTER          router host-override sync: none | opnsense
#                                 (default: none; see scripts/sync-internal-dns.py)
#     INTERNAL_DNS_ADAPTER=opnsense requires: OPNSENSE_URL, OPNSENSE_API_KEY,
#     OPNSENSE_API_SECRET; optional OPNSENSE_TLS_VERIFY (default: false)
#   MEDIA_ROOT                    media pool holding movies/, tv/, music/, ...
#                                  (default: /srv/mergerfs/media)
#
# Service settings (Plex's port, the TV remote, ...) are optional too. Each
# service's env.sh lists them, with their defaults, in its _defaults hook.
#
# Exit codes:
#   0  .env written successfully
#   1  validation error (message printed to stderr)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"

# shellcheck source=env-lib.sh
source "${SCRIPT_DIR}/env-lib.sh"

# --- Required inputs ---------------------------------------------------------
CERTBOT_EMAIL="${CERTBOT_EMAIL:-}"
DNS_PROVIDER="${DNS_PROVIDER:-}"
DOMAIN="${DOMAIN:-}"
COMPOSE_PROFILES="${COMPOSE_PROFILES:-}"

[ -n "$CERTBOT_EMAIL" ]  || fail "CERTBOT_EMAIL is required."
[ -n "$DNS_PROVIDER" ]   || fail "DNS_PROVIDER is required (none | noip | cloudflare)."
[ -n "$DOMAIN" ]         || fail "DOMAIN is required (e.g. myserver.ddns.net, home.example.com)."

# Required rather than generated: a new one on every run wouldn't match WUD's.
WUD_AUTH_ADMIN_PASSWORD="${WUD_AUTH_ADMIN_PASSWORD:-}"
[ -n "$WUD_AUTH_ADMIN_PASSWORD" ] || fail "WUD_AUTH_ADMIN_PASSWORD is required."

[ -n "$COMPOSE_PROFILES" ] \
    || echo "Warning: COMPOSE_PROFILES is empty; only infrastructure containers will start." >&2

# --- Provider-specific required inputs ---------------------------------------
NOIP_USERNAME="${NOIP_USERNAME:-}"
NOIP_PASSWORD="${NOIP_PASSWORD:-}"
NOIP_HOSTNAMES=""
CF_API_TOKEN="${CF_API_TOKEN:-}"

case "${DNS_PROVIDER}" in
    noip)
        [ -n "$NOIP_USERNAME" ] || fail "NOIP_USERNAME is required when DNS_PROVIDER=noip."
        [ -n "$NOIP_PASSWORD" ] || fail "NOIP_PASSWORD is required when DNS_PROVIDER=noip."
        NOIP_HOSTNAMES="all.ddnskey.com"
        ;;
    cloudflare)
        [ -n "$CF_API_TOKEN" ] || fail "CF_API_TOKEN is required when DNS_PROVIDER=cloudflare."
        ;;
    none)
        ;;
    *)
        fail "DNS_PROVIDER must be 'none', 'noip', or 'cloudflare'. Got: '${DNS_PROVIDER}'."
        ;;
esac

# --- Internal DNS adapter (router host override) ------------------------------
INTERNAL_DNS_ADAPTER="${INTERNAL_DNS_ADAPTER:-}"
OPNSENSE_URL="${OPNSENSE_URL:-}"
OPNSENSE_API_KEY="${OPNSENSE_API_KEY:-}"
OPNSENSE_API_SECRET="${OPNSENSE_API_SECRET:-}"
OPNSENSE_TLS_VERIFY="${OPNSENSE_TLS_VERIFY:-false}"

case "${INTERNAL_DNS_ADAPTER}" in
    "" | none)
        INTERNAL_DNS_ADAPTER=""
        ;;
    opnsense)
        [ -n "$OPNSENSE_URL" ]        || fail "OPNSENSE_URL is required when INTERNAL_DNS_ADAPTER=opnsense."
        [ -n "$OPNSENSE_API_KEY" ]    || fail "OPNSENSE_API_KEY is required when INTERNAL_DNS_ADAPTER=opnsense."
        [ -n "$OPNSENSE_API_SECRET" ] || fail "OPNSENSE_API_SECRET is required when INTERNAL_DNS_ADAPTER=opnsense."
        case "${OPNSENSE_TLS_VERIFY}" in
            true|false) ;;
            *) fail "OPNSENSE_TLS_VERIFY must be 'true' or 'false'. Got: '${OPNSENSE_TLS_VERIFY}'." ;;
        esac
        ;;
    *)
        fail "INTERNAL_DNS_ADAPTER must be 'none' or 'opnsense'. Got: '${INTERNAL_DNS_ADAPTER}'."
        ;;
esac

# --- LOCAL_IP: auto-detect if not supplied -----------------------------------
LOCAL_IP="${LOCAL_IP:-}"
if [ -z "$LOCAL_IP" ]; then
    LOCAL_IP="$(detect_local_ip)"
    [ -n "$LOCAL_IP" ] \
        || fail "Could not auto-detect LOCAL_IP. Set it explicitly via the LOCAL_IP env var."
    echo "Auto-detected LOCAL_IP: ${LOCAL_IP}" >&2
else
    validate_ipv4 "$LOCAL_IP" \
        || fail "LOCAL_IP '${LOCAL_IP}' is not a valid IPv4 address."
    if ! is_private_ipv4 "$LOCAL_IP"; then
        echo "Warning: LOCAL_IP '${LOCAL_IP}' is not in a private RFC-1918 range." >&2
    fi
fi

# --- Optional inputs with defaults -------------------------------------------
DNS1="${DNS1:-1.1.1.1}"
DNS2="${DNS2:-8.8.8.8}"
WUD_AUTH_ADMIN_USER="${WUD_AUTH_ADMIN_USER:-admin}"
TZ="${TZ:-$(detect_timezone)}"
if [ -z "$TZ" ]; then
    TZ="Etc/UTC"
    echo "Warning: could not detect the server's timezone; using Etc/UTC." >&2
fi
valid_timezone "$TZ" || fail "TZ '${TZ}' is not a known timezone (e.g. America/Los_Angeles)."
MEDIA_ROOT="${MEDIA_ROOT:-/srv/mergerfs/media}"
MEDIA_ROOT="${MEDIA_ROOT%/}"

# --- Display apps: at most one -----------------------------------------------
# They'd fight over the HDMI output, so keep the first in SERVICES order.
_display=""
for name in "${SERVICES[@]}"; do
    if [ "${SERVICE_GROUP[$name]}" != "display" ] || ! profile_enabled "$name"; then
        continue
    fi
    if [ -z "${_display}" ]; then
        _display="$name"
        continue
    fi
    echo "Warning: ${_display} and ${name} both drive the HDMI display, so ${name} has been disabled." >&2
    _profiles=",${COMPOSE_PROFILES},"
    _profiles="${_profiles//,${name},/,}"
    _profiles="${_profiles#,}"
    COMPOSE_PROFILES="${_profiles%,}"
done

# --- Service settings ---------------------------------------------------------
run_hooks defaults all
run_hooks validate

# --- Write .env --------------------------------------------------------------
write_env "${ENV_FILE}"
