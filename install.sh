#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/opt/babaei-v2"
STATE_DIR="/var/lib/babaei-v2"
ETC_DIR="/etc/babaei-v2"
ENV_FILE="$ETC_DIR/babaei.env"
PUBLIC_HOST=""
RESTORE_DB=""
SKIP_FIREWALL="true"

usage() {
  cat <<'EOF'
Babaei installer

Usage:
  sudo bash install.sh [--host DOMAIN_OR_IP] [--restore-db /path/to/backup.sqlite3] [--configure-firewall]

Run this script from the root of a clean Babaei source checkout.
The installer creates a separate /opt/babaei-v2 installation and never modifies
an existing application directory or database.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) PUBLIC_HOST="${2:-}"; shift 2 ;;
    --restore-db) RESTORE_DB="${2:-}"; shift 2 ;;
    --configure-firewall) SKIP_FIREWALL="false"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1"; usage; exit 2 ;;
  esac
done

if [[ "$EUID" -ne 0 ]]; then
  echo "Run as root: sudo bash install.sh" >&2
  exit 1
fi

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -f "$SOURCE_DIR/main.py" || ! -f "$SOURCE_DIR/requirements.txt" ]]; then
  echo "Run install.sh from the Babaei source repository root." >&2
  exit 1
fi
if [[ -e "$APP_DIR" ]]; then
  echo "$APP_DIR already exists. This installer will not overwrite it." >&2
  echo "Use the release updater for an existing installation." >&2
  exit 1
fi
if [[ -e "$STATE_DIR/babaei-v2.sqlite3" ]]; then
  echo "Database already exists at $STATE_DIR/babaei-v2.sqlite3; refusing to overwrite." >&2
  exit 1
fi
if [[ -d "$STATE_DIR" ]] && find "$STATE_DIR" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
  echo "$STATE_DIR is not empty; refusing to overwrite existing state." >&2
  exit 1
fi
if [[ -e "$ENV_FILE" ]]; then
  echo "$ENV_FILE already exists; refusing to overwrite private configuration." >&2
  exit 1
fi

if [[ -z "$PUBLIC_HOST" ]]; then
  if ! command -v curl >/dev/null 2>&1; then
    apt-get update
    apt-get install -y curl
  fi
  PUBLIC_HOST="$(curl -4 -fsS --max-time 10 https://api.ipify.org || true)"
  if [[ -z "$PUBLIC_HOST" ]]; then
    echo "Could not detect the public IPv4 address. Re-run with --host DOMAIN_OR_IP." >&2
    exit 1
  fi
fi
HOST_KIND="$(python3 - "$PUBLIC_HOST" <<'PYHOST'
import ipaddress, re, sys
host = sys.argv[1]
try:
    address = ipaddress.ip_address(host)
    if address.version != 4:
        raise SystemExit("IPv6 IP certificate setup is not enabled by this installer yet")
    if not address.is_global:
        raise SystemExit("Enter a public, globally routable IPv4 address")
    print("ipv4")
except ValueError:
    if ("." not in host or len(host) > 253
            or not host.rsplit(".", 1)[-1].isalpha()
            or not re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*", host)):
        raise SystemExit("Enter a valid bare domain name or public IPv4 address")
    print("domain")
PYHOST
)"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl gnupg debian-keyring debian-archive-keyring \
  apt-transport-https rsync git openssh-server python3 python3-venv python3-pip ufw sudo

# Install Caddy from its official Debian repository.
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

if ! id babaei-v2 >/dev/null 2>&1; then
  useradd --system --home-dir "$STATE_DIR" --create-home --shell /usr/sbin/nologin babaei-v2
fi
install -d -o babaei-v2 -g babaei-v2 -m 0700 "$STATE_DIR"
install -d -o root -g babaei-v2 -m 0770 "$ETC_DIR"
install -d -o root -g root -m 0755 "$APP_DIR"

rsync -a --delete \
  --include='.env.example' --exclude='.env' --exclude='.env.*' \
  --exclude='.git/' --exclude='.venv/' --exclude='venv/' \
  --exclude='data/' --exclude='backups/' --exclude='__pycache__/' \
  --exclude='*.pyc' --exclude='*.bak' --exclude='*.bak_*' \
  --exclude='*.db' --exclude='*.sqlite' --exclude='*.sqlite3' \
  --exclude='*.pem' --exclude='*.key' --exclude='*.crt' --exclude='*.cer' \
  --exclude='*.p12' --exclude='*.pfx' --exclude='*.tar' --exclude='*.tar.gz' --exclude='*.zip' \
  "$SOURCE_DIR/" "$APP_DIR/"
chown -R root:root "$APP_DIR"
find "$APP_DIR" -type d -exec chmod 0755 {} +
find "$APP_DIR" -type f -exec chmod 0644 {} +
chmod 0755 "$APP_DIR/install.sh" "$APP_DIR/scripts/create_password_hash.py"

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

LEGACY_DB="false"
if [[ -n "$RESTORE_DB" ]]; then
  if [[ ! -f "$RESTORE_DB" ]]; then
    echo "Restore database file not found: $RESTORE_DB" >&2
    exit 1
  fi
  LEGACY_DB="$(python3 - "$RESTORE_DB" <<'PYSQL'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
try:
    result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SystemExit("Database integrity check failed; refusing import")
    columns = {row[1] for row in conn.execute('PRAGMA table_info("orders")')}
    print("true" if "panel_key" not in columns else "false")
finally:
    conn.close()
PYSQL
)"
  install -o babaei-v2 -g babaei-v2 -m 0600 "$RESTORE_DB" "$STATE_DIR/babaei-v2.sqlite3"
fi

# Generate the private .env-style file. The API tokens and bot token are entered
# with hidden input and are never echoed by this script.
REMOTE_URL="$(git -C "$SOURCE_DIR" config --get remote.origin.url 2>/dev/null || true)"
GITHUB_REPO="$(python3 - "$REMOTE_URL" <<'PYREPO'
import re, sys
url = sys.argv[1]
match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
print(match.group(1) if match else "depyousi/babaei-v2")
PYREPO
)"
CONFIG_ARGS=(--env-output "$ENV_FILE" --db-path "$STATE_DIR/babaei-v2.sqlite3"
             --github-repo "$GITHUB_REPO" --public-host "$PUBLIC_HOST")
if [[ "$LEGACY_DB" == "true" ]]; then
  CONFIG_ARGS+=(--legacy-db)
fi
"$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/configure_install.py" "${CONFIG_ARGS[@]}"
chown root:babaei-v2 "$ENV_FILE"
chmod 0660 "$ENV_FILE"
install -d -o root -g root -m 0700 /etc/babaei-v2-release
cat > /etc/babaei-v2-release/release.conf <<EOF
BABAIE_GITHUB_REPO=$GITHUB_REPO
PUBLIC_HOST=$PUBLIC_HOST
EOF
chown root:root /etc/babaei-v2-release/release.conf
chmod 0600 /etc/babaei-v2-release/release.conf

# Install the narrowly scoped systemd units and sudoers policy.
install -o root -g root -m 0644 "$APP_DIR/deploy/babaei-v2-bot.service" /etc/systemd/system/babaei-v2-bot.service
install -o root -g root -m 0644 "$APP_DIR/deploy/babaei-v2-web.service" /etc/systemd/system/babaei-v2-web.service
install -o root -g root -m 0440 "$APP_DIR/deploy/babaei-v2.sudoers" /etc/sudoers.d/babaei-v2-bot
visudo -cf /etc/sudoers.d/babaei-v2-bot >/dev/null

# Caddy obtains and renews a publicly trusted certificate automatically.
CADDY_SITE_TMP="$(mktemp /tmp/babaei-caddy-site.XXXXXX)"
if [[ "$HOST_KIND" == "ipv4" ]]; then
  CADDY_VERSION="$(caddy version | awk '{print $1}' | sed 's/^v//')"
  if [[ "$(printf '%s\n' 2.10.2 "$CADDY_VERSION" | sort -V | head -n1)" != "2.10.2" ]]; then
    echo "Caddy $CADDY_VERSION is too old for the tested IP-certificate path; need 2.10.2 or newer." >&2
    exit 1
  fi
  cat > "$CADDY_SITE_TMP" <<EOF
$PUBLIC_HOST {
    tls {
        issuer acme {
            profile shortlived
            disable_tlsalpn_challenge
        }
    }
    encode zstd gzip
    reverse_proxy 127.0.0.1:8080
}
EOF
else
  cat > "$CADDY_SITE_TMP" <<EOF
$PUBLIC_HOST {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8080
}
EOF
fi
bash "$SOURCE_DIR/scripts/install_caddy_site.sh" babaei-v2 "$CADDY_SITE_TMP"
rm -f "$CADDY_SITE_TMP"

if [[ "$SKIP_FIREWALL" != "true" ]]; then
  echo "WARNING: enabling UFW may block existing services on ports other than SSH/80/443." >&2
  echo "Review all existing service ports before using --configure-firewall." >&2
  SSH_PORT="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}' || true)"
  if [[ "$SSH_PORT" =~ ^[0-9]+$ ]]; then
    ufw allow "$SSH_PORT/tcp"
  else
    ufw allow OpenSSH
  fi
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw --force enable
fi

systemctl daemon-reload
systemctl enable babaei-v2-bot.service
systemctl enable --now babaei-v2-web.service
systemctl enable caddy.service
systemctl restart caddy.service

HEALTH_URL="https://$PUBLIC_HOST/healthz"
echo "Waiting for a valid HTTPS certificate and application health check..."
HEALTH_OK="false"
for attempt in $(seq 1 90); do
  if curl --fail --silent --connect-timeout 5 --max-time 10 "$HEALTH_URL" >/dev/null 2>&1; then
    HEALTH_OK="true"
    break
  fi
  sleep 2
done
if [[ "$HEALTH_OK" != "true" ]]; then
  echo >&2
  echo "HTTPS health check failed. Installation is NOT marked successful." >&2
  echo "Check DNS (for domains), inbound ports 80/443, Caddy logs and certificate support." >&2
  systemctl status babaei-v2-web.service --no-pager || true
  journalctl -u caddy.service -n 40 --no-pager || true
  echo "After fixing DNS/ports, retry with: curl -fsS $HEALTH_URL" >&2
  exit 1
fi

echo
echo "Babaei installed."
echo "Admin URL: https://$PUBLIC_HOST/"
echo "Bot service: systemctl status babaei-v2-bot.service"
echo "Complete bot token, support, admin IDs and panel setup in the web admin before starting the bot."
echo "Web service: systemctl status babaei-v2-web.service"
echo "Private configuration: $ENV_FILE"
echo "Database: $STATE_DIR/babaei-v2.sqlite3"
echo "The database is private and is not stored in the GitHub repository."
echo "Existing firewall rules were left unchanged by default."
