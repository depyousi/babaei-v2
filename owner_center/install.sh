#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$EUID" -ne 0 ]]; then
  echo "Run as root: sudo bash owner_center/install.sh" >&2
  exit 1
fi
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="/opt/babaei-owner"
STATE_DIR="/var/lib/babaei-owner"
ETC_DIR="/etc/babaei-owner"
ENV_FILE="$ETC_DIR/owner.env"
if [[ -e "$APP_DIR" || -e "$ENV_FILE" ]]; then
  echo "Owner Center is already installed; refusing to overwrite it." >&2
  exit 1
fi
if [[ -d "$STATE_DIR" ]] && find "$STATE_DIR" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
  echo "$STATE_DIR is not empty; refusing to overwrite existing owner data." >&2
  exit 1
fi
read -r -p "Owner Center public domain or public IPv4 (DNS must point to this VPS): " HOST
HOST_KIND="$(python3 - "$HOST" <<'PYHOST'
import ipaddress, re, sys
value=sys.argv[1]
try:
    address=ipaddress.ip_address(value)
    if address.version != 4 or not address.is_global:
        raise SystemExit("Only a public IPv4 address is supported")
    print("ipv4")
except ValueError:
    if not re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}", value):
        raise SystemExit("Enter a valid domain or public IPv4 address")
    print("domain")
PYHOST
)"
REMOTE_URL="$(git -C "$SOURCE_DIR" config --get remote.origin.url 2>/dev/null || true)"
GITHUB_REPO="$(python3 - "$REMOTE_URL" <<'PYREPO'
import re, sys
match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", sys.argv[1])
print(match.group(1) if match else "")
PYREPO
)"
if [[ ! "$GITHUB_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  read -r -p "GitHub repository (owner/name): " GITHUB_REPO
fi
if [[ ! "$GITHUB_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  echo "GitHub repository must be in owner/name format." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl gnupg debian-keyring debian-archive-keyring \
  apt-transport-https rsync openssh-server python3 python3-venv ufw sudo
install -d -m 0755 /usr/share/keyrings
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
  | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
  | tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
# Never stop or replace an existing Nginx/Apache listener. This installer uses Caddy
# directly on public ports 80/443; if another web server owns either port, abort safely.
LISTENERS="$(ss -H -ltnp '( sport = :80 or sport = :443 )' 2>/dev/null || true)"
if [[ -n "$LISTENERS" ]]; then
  while IFS= read -r listener; do
    if [[ "$listener" != *caddy* ]]; then
      echo "A non-Caddy service already listens on port 80 or 443. No web server was changed." >&2
      echo "Use a separate public host/VPS or prepare the existing reverse proxy before installing." >&2
      exit 1
    fi
  done <<< "$LISTENERS"
fi

apt-get update
apt-get install -y caddy
if [[ "$HOST_KIND" == "ipv4" ]]; then
  CADDY_VERSION="$(caddy version | awk '{print $1}' | sed 's/^v//')"
  if [[ "$(printf '%s\n' "2.10.2" "$CADDY_VERSION" | sort -V | head -n1)" != "2.10.2" ]]; then
    echo "Caddy 2.10.2 or newer is required for public IP certificates." >&2
    exit 1
  fi
fi

if ! id babaei-owner >/dev/null 2>&1; then
  useradd --system --home-dir "$STATE_DIR" --create-home --shell /usr/sbin/nologin babaei-owner
fi
install -d -o babaei-owner -g babaei-owner -m 0700 "$STATE_DIR"
install -d -o root -g babaei-owner -m 0750 "$ETC_DIR"
install -d -o root -g root -m 0755 "$APP_DIR"
rsync -a --exclude='.env' --exclude='.env.*' --exclude='*.db' --exclude='*.sqlite*' \
  --exclude='*.pem' --exclude='*.key' --exclude='*.crt' --exclude='__pycache__/' \
  "$SOURCE_DIR/owner_center/" "$APP_DIR/owner_center/"
rsync -a "$SOURCE_DIR/deploy/babaei-owner-center.service" "$APP_DIR/owner-center.service"
chown -R root:root "$APP_DIR"
find "$APP_DIR" -type d -exec chmod 0755 {} +
find "$APP_DIR" -type f -exec chmod 0644 {} +
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/owner_center/requirements.txt"

ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
cat > "$ENV_FILE" <<EOF
OWNER_CENTER_DB_PATH=$STATE_DIR/owner.sqlite3
OWNER_CENTER_ADMIN_TOKEN=$ADMIN_TOKEN
OWNER_CENTER_PUBLIC_HOST=$HOST
BABAIE_GITHUB_REPO=$GITHUB_REPO
EOF
chown root:babaei-owner "$ENV_FILE"
chmod 0640 "$ENV_FILE"
install -o root -g root -m 0644 "$APP_DIR/owner-center.service" /etc/systemd/system/babaei-owner-center.service

CADDY_SITE_TMP="$(mktemp /tmp/babaei-owner-caddy-site.XXXXXX)"
if [[ "$HOST_KIND" == "ipv4" ]]; then
  cat > "$CADDY_SITE_TMP" <<EOF
$HOST {
    tls {
        issuer acme {
            profile shortlived
            disable_tlsalpn_challenge
        }
    }
    encode zstd gzip
    reverse_proxy 127.0.0.1:8082
}
EOF
else
  cat > "$CADDY_SITE_TMP" <<EOF
$HOST {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8082
}
EOF
fi
bash "$SOURCE_DIR/scripts/install_caddy_site.sh" babaei-owner "$CADDY_SITE_TMP"
rm -f "$CADDY_SITE_TMP"

# Preserve the host firewall: enabling UFW here could block other services\n# (for example an existing Sanaei panel on a non-standard port).\necho "Existing firewall configuration was left unchanged. Ensure inbound TCP 80/443 are allowed."\nsystemctl daemon-reload
systemctl enable --now babaei-owner-center.service
systemctl enable caddy.service
systemctl restart caddy.service

HEALTH_OK=false
for attempt in $(seq 1 90); do
  if curl --fail --silent --connect-timeout 5 --max-time 10 "https://$HOST/healthz" >/dev/null 2>&1; then
    HEALTH_OK=true
    break
  fi
  sleep 2
done
if [[ "$HEALTH_OK" != "true" ]]; then
  echo "Owner Center HTTPS health check failed. Check DNS, ports and Caddy logs." >&2
  journalctl -u caddy.service -n 40 --no-pager || true
  exit 1
fi

echo "Owner Center is available at https://$HOST"
echo "Admin bearer token (shown once; store it securely):"
echo "$ADMIN_TOKEN"
echo "Register a store with: sudo -u babaei-owner /opt/babaei-owner/.venv/bin/python /opt/babaei-owner/owner_center/register_store.py --key STORE_KEY --name 'Store name'"
echo "Update Owner Center later with: sudo bash /opt/babaei-owner/owner_center/update.sh"
