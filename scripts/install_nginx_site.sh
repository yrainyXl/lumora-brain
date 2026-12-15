#!/usr/bin/env bash
# Install (or refresh) the independent nginx site for Lumora Brain.
#
#   sudo EMAIL=you@example.com ./scripts/install_nginx_site.sh
#   sudo ./scripts/install_nginx_site.sh --rollback
#
# Guarantees:
#   * only touches /etc/nginx/sites-{available,enabled}/lumora-brain.conf
#   * refuses to run if the domain is already declared elsewhere
#   * tests on every step and restores the previous state on failure
#   * never proxies plaintext HTTP; backend stays on 127.0.0.1:8021
set -euo pipefail

DOMAIN="${DOMAIN:-brain.example.com}"
EMAIL="${EMAIL:-}"
ROLLBACK=0
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FINAL_CONF="$SRC_DIR/deploy/nginx/lumora-brain.conf"
HTTP_CONF="$SRC_DIR/deploy/nginx/lumora-brain-http.conf"
AVAIL="/etc/nginx/sites-available/lumora-brain.conf"
ENABLED="/etc/nginx/sites-enabled/lumora-brain.conf"
ACME_ROOT="/var/www/letsencrypt"
BACKUP_DIR="/etc/nginx/lumora-brain-backups"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="$BACKUP_DIR/lumora-brain.conf.$STAMP.bak"
HAD_SITE=0
ORIG_LINK=""

log() { printf '[%s] %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
fail() { log "ERROR: $*" >&2; exit 1; }
post_fail() { log "ERROR: $*" >&2; restore_previous; exit 1; }

usage() {
    cat <<EOF
Usage: sudo [EMAIL=you@example.com] [DOMAIN=brain.example.com] $0
       sudo $0 --rollback

Requires root. On first run it issues a Let's Encrypt certificate via the
HTTP-01 webroot (DNS A record must already point to this server).
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --rollback) ROLLBACK=1 ;;
        --email) EMAIL="${2:?missing value for --email}"; shift ;;
        --domain) DOMAIN="${2:?missing value for --domain}"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "unknown argument: $1" ;;
    esac
    shift
done

[[ $EUID -eq 0 ]] || fail "must run as root (sudo)"
command -v nginx >/dev/null || fail "nginx not found"
[[ -d /etc/nginx/sites-enabled ]] || fail "unexpected nginx layout"

reload_nginx() {
    if systemctl is-active --quiet nginx 2>/dev/null; then
        systemctl reload nginx
    else
        nginx -s reload
    fi
}

restore_previous() {
    set +e
    trap - ERR
    log "restoring previous nginx state"
    if [[ "$HAD_SITE" -eq 1 && -f "$BACKUP_FILE" ]]; then
        cp -a "$BACKUP_FILE" "$AVAIL"
    else
        rm -f "$AVAIL"
    fi
    if [[ -n "$ORIG_LINK" ]]; then
        ln -sfn "$ORIG_LINK" "$ENABLED"
    else
        rm -f "$ENABLED"
    fi
    if nginx -t; then
        reload_nginx
    else
        log "WARN: restored files do not pass nginx -t; manual inspection required"
    fi
}

if [[ "$ROLLBACK" -eq 1 ]]; then
    [[ -f "$BACKUP_DIR/last.state" ]] || fail "no rollback state found"
    # shellcheck disable=SC1091
    source "$BACKUP_DIR/last.state"
    HAD_SITE="${HAD_SITE:-0}"
    ORIG_LINK="${ORIG_LINK:-}"
    restore_previous
    log "rollback complete (had_site=$HAD_SITE)"
    exit 0
fi

[[ -f "$FINAL_CONF" && -f "$HTTP_CONF" ]] || fail "site templates not found under $SRC_DIR/deploy/nginx"

# ---------------------------------------------------------------- preflight
log "baseline nginx configuration test"
nginx -t || fail "nginx is already unhealthy; refusing to change anything"

if grep -R -F --include='*.conf' -l "server_name $DOMAIN" /etc/nginx/sites-enabled /etc/nginx/conf.d \
    2>/dev/null | grep -v -F -e "$AVAIL" -e "$ENABLED" | grep -q .; then
    fail "server_name $DOMAIN already declared by another site; refusing to conflict"
fi

RESOLVED="$(getent ahostsv4 "$DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ')"
log "DNS A for $DOMAIN: ${RESOLVED:-<none>}"
[[ -n "$RESOLVED" ]] || fail "DNS not ready: add an A record for $DOMAIN pointing to this server first"

PUBLIC_IP="$(curl -4 -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
if [[ -n "$PUBLIC_IP" ]]; then
    if ! echo "$RESOLVED" | tr ' ' '\n' | grep -qx "$PUBLIC_IP"; then
        log "WARN: $DOMAIN ($RESOLVED) does not match this host's public IP ($PUBLIC_IP)"
    fi
fi

# ---------------------------------------------------------------- backup
mkdir -p "$BACKUP_DIR"
if [[ -f "$AVAIL" ]]; then
    cp -a "$AVAIL" "$BACKUP_FILE"
    HAD_SITE=1
fi
ORIG_LINK="$(readlink "$ENABLED" 2>/dev/null || true)"
{
    printf 'HAD_SITE=%s\n' "$HAD_SITE"
    printf 'ORIG_LINK=%s\n' "$ORIG_LINK"
    printf 'BACKUP_FILE=%s\n' "$BACKUP_FILE"
} > "$BACKUP_DIR/last.state"
log "backup state saved (had_site=$HAD_SITE)"

trap 'log "change failed"; restore_previous; exit 1' ERR

# ---------------------------------------------------------------- step 1: HTTP only
log "installing HTTP-only bootstrap (ACME path only)"
install -m 0644 "$HTTP_CONF" "$AVAIL"
ln -sfn "$AVAIL" "$ENABLED"
nginx -t
reload_nginx

mkdir -p "$ACME_ROOT/.well-known/acme-challenge"
TOKEN="lumora-$RANDOM$RANDOM"
printf '%s' "$TOKEN" > "$ACME_ROOT/.well-known/acme-challenge/$TOKEN"
chmod 0644 "$ACME_ROOT/.well-known/acme-challenge/$TOKEN"
GOT="$(curl -fsS --max-time 5 -H "Host: $DOMAIN" \
    "http://127.0.0.1/.well-known/acme-challenge/$TOKEN" 2>/dev/null || true)"
rm -f "$ACME_ROOT/.well-known/acme-challenge/$TOKEN"
[[ "$GOT" == "$TOKEN" ]] || fail "ACME challenge path is not served correctly (got: ${GOT:-<empty>})"
log "ACME challenge path verified"

# ---------------------------------------------------------------- step 2: certificate
CERT="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
if [[ -f "$CERT" ]]; then
    log "certificate already present, reusing"
else
    [[ -n "$EMAIL" ]] || fail "first issuance needs an email: EMAIL=you@example.com $0"
    log "requesting certificate via certbot webroot"
    certbot certonly --webroot -w "$ACME_ROOT" -d "$DOMAIN" \
        --non-interactive --agree-tos -m "$EMAIL" --keep-until-expiring
fi

# ---------------------------------------------------------------- step 3: TLS site
log "installing final TLS configuration"
install -m 0644 "$FINAL_CONF" "$AVAIL"
nginx -t
reload_nginx

# ---------------------------------------------------------------- verification
verify_code() {
    curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
        --resolve "$1:443:127.0.0.1" "https://$1$2" 2>/dev/null || true
}

CODE_HEALTH="$(verify_code "$DOMAIN" /healthz)"
CODE_AUTH="$(verify_code "$DOMAIN" /api/v1/records)"
CODE_READY="$(verify_code "$DOMAIN" /readyz)"
log "verify: healthz=$CODE_HEALTH api_without_token=$CODE_AUTH readyz=$CODE_READY"
[[ "$CODE_HEALTH" == "200" ]] || post_fail "healthz check failed ($CODE_HEALTH)"
[[ "$CODE_AUTH" == "401" ]] || post_fail "anonymous API should be 401, got $CODE_AUTH"
[[ "$CODE_READY" == "404" ]] || post_fail "readyz should be hidden (404), got $CODE_READY"

for host in ${CHECK_EXISTING_HOSTS:-}; do
    code="$(verify_code "$host" /)"
    log "existing site $host -> $code"
    case "$code" in
        200|301|302|401|403|404) ;;
        *) post_fail "existing site $host looks broken (HTTP $code)" ;;
    esac
done

if ss -ltn 2>/dev/null | grep -qE '(^|[[:space:]])(0\.0\.0\.0|\[::\]):8021'; then
    post_fail "backend appears to be bound publicly on 8021"
fi
ss -ltn 2>/dev/null | grep -q '127.0.0.1:8021' || log "WARN: 127.0.0.1:8021 not listening"

log "site https://$DOMAIN is live"
log "rollback if needed: sudo $0 --rollback"
