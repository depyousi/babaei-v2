#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/opt/babaei-v2"
STATE_DIR="/var/lib/babaei-v2"
ENV_FILE="/etc/babaei-v2/babaei.env"
TMP_DIR=""

cleanup() {
  if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then rm -rf "$TMP_DIR"; fi
}
trap cleanup EXIT

if [[ "$EUID" -ne 0 ]]; then
  echo "Run as root: sudo bash /opt/babaei-v2/scripts/update.sh" >&2
  exit 1
fi
if [[ ! -x "$APP_DIR/.venv/bin/python" || ! -f "$ENV_FILE" ]]; then
  echo "Babaei installation was not found." >&2
  exit 1
fi

RELEASE_CONF="/etc/babaei-v2-release/release.conf"
if [[ ! -f "$RELEASE_CONF" ]]; then
  echo "Root-owned release configuration is missing." >&2
  exit 1
fi
# This file is root-owned and mode 0600; app processes cannot change the release source.
source "$RELEASE_CONF"
REPO="${BABAIE_GITHUB_REPO:-}"
PUBLIC_HOST="${PUBLIC_HOST:-}"
if [[ ! "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ || -z "$PUBLIC_HOST" ]]; then
  echo "Release repository or public host is invalid." >&2
  exit 1
fi
if [[ ! "$PUBLIC_HOST" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]]; then
  python3 - "$PUBLIC_HOST" <<'PYHOST'
import ipaddress, sys
try:
    address = ipaddress.ip_address(sys.argv[1])
    if address.version != 4 or not address.is_global:
        raise ValueError
except ValueError:
    raise SystemExit("Release public host is invalid")
PYHOST
fi
DB_PATH="$("$APP_DIR/.venv/bin/python" - "$ENV_FILE" <<'PYDB'
import sys
from dotenv import dotenv_values
print(dotenv_values(sys.argv[1]).get("DB_PATH", ""))
PYDB
)"
if [[ -z "$DB_PATH" || ! -f "$DB_PATH" || -L "$DB_PATH" ]]; then
  echo "Database path from private configuration is missing or unsafe." >&2
  exit 1
fi
STATE_REAL="$(realpath -e "$STATE_DIR")"
DB_REAL="$(realpath -e "$DB_PATH")"
case "$DB_REAL" in "$STATE_REAL"/*) ;; *) echo "Database path must remain inside $STATE_DIR." >&2; exit 1 ;; esac

TMP_DIR="$(mktemp -d /tmp/babaei-update.XXXXXX)"
API_URL="https://api.github.com/repos/$REPO/releases/latest"
curl --fail --silent --show-error -H 'Accept: application/vnd.github+json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' "$API_URL" -o "$TMP_DIR/release.json"

python3 - "$TMP_DIR/release.json" "$TMP_DIR/assets.env" <<'PY'
import json, sys
release = json.load(open(sys.argv[1], encoding="utf-8"))
assets = {item["name"]: item["browser_download_url"] for item in release.get("assets", [])}
archive = assets.get("babaei-release.tar.gz")
checksum = assets.get("babaei-release.tar.gz.sha256")
if not archive or not checksum or release.get("draft") or release.get("prerelease"):
    raise SystemExit("Latest stable GitHub release is missing the signed-off source archive/checksum")
with open(sys.argv[2], "w", encoding="utf-8") as f:
    f.write(release.get("tag_name", "") + "\n")
    f.write(archive + "\n")
    f.write(checksum + "\n")
PY
mapfile -t ASSETS < "$TMP_DIR/assets.env"
TAG="${ASSETS[0]}"
ARCHIVE_URL="${ASSETS[1]}"
CHECKSUM_URL="${ASSETS[2]}"
if [[ ! "$TAG" =~ ^v?[A-Za-z0-9._-]+$ ]]; then
  echo "Release tag contains unsupported characters." >&2
  exit 1
fi
if [[ "$ARCHIVE_URL" != "https://github.com/$REPO/releases/download/"* || "$CHECKSUM_URL" != "https://github.com/$REPO/releases/download/"* ]]; then
  echo "Release assets are not hosted at the expected GitHub repository." >&2
  exit 1
fi
if [[ -z "$TAG" || -z "$ARCHIVE_URL" || -z "$CHECKSUM_URL" ]]; then
  echo "Invalid release metadata." >&2
  exit 1
fi

echo "Available stable release: $TAG"
read -r -p "Install this release? Type YES to continue: " APPROVE
if [[ "$APPROVE" != "YES" ]]; then
  echo "Update cancelled."
  exit 0
fi

curl --fail --location --silent --show-error "$ARCHIVE_URL" -o "$TMP_DIR/babaei-release.tar.gz"
curl --fail --location --silent --show-error "$CHECKSUM_URL" -o "$TMP_DIR/babaei-release.tar.gz.sha256"
(
  cd "$TMP_DIR"
  sha256sum --check babaei-release.tar.gz.sha256
)

# Extract only regular files/directories and reject traversal, links and special files.
mkdir "$TMP_DIR/source"
python3 - "$TMP_DIR/babaei-release.tar.gz" "$TMP_DIR/source" <<'PY'
import pathlib, sys, tarfile
archive = pathlib.Path(sys.argv[1])
dest = pathlib.Path(sys.argv[2]).resolve()
with tarfile.open(archive, "r:gz") as tar:
    members = tar.getmembers()
    for member in members:
        target = (dest / member.name).resolve()
        if not target.is_relative_to(dest):
            raise SystemExit("Release archive contains an unsafe path")
        if not (member.isdir() or member.isfile()):
            raise SystemExit("Release archive contains a link or special file")
    for member in members:
        tar.extract(member, path=dest, set_attrs=False)
if not (dest / "main.py").is_file() or not (dest / "requirements.txt").is_file():
    raise SystemExit("Release archive does not look like a Babaei source tree")
PY

# Take a database backup before changing code.
BACKUP_DIR="$STATE_DIR/backups"
install -d -o babaei-v2 -g babaei-v2 -m 0700 "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
DB_PATH="$("$APP_DIR/.venv/bin/python" - "$ENV_FILE" <<'PY'
import sys
from dotenv import dotenv_values
print(dotenv_values(sys.argv[1]).get("DB_PATH", ""))
PY
)"
if [[ -z "$DB_PATH" || ! -f "$DB_PATH" ]]; then
  echo "Database path from private configuration is missing." >&2
  exit 1
fi
python3 - "$DB_PATH" "$BACKUP_DIR/backup_before_${TAG}_${STAMP}.sqlite3" <<'PY'
import os, sqlite3, sys
source = sqlite3.connect(sys.argv[1])
target = sqlite3.connect(sys.argv[2])
try:
    source.backup(target)
    target.commit()
    check = target.execute("PRAGMA integrity_check").fetchone()[0]
    if check != "ok":
        raise SystemExit("Pre-update database backup failed integrity check")
finally:
    target.close(); source.close()
os.chmod(sys.argv[2], 0o600)
PY
chown babaei-v2:babaei-v2 "$BACKUP_DIR/backup_before_${TAG}_${STAMP}.sqlite3"

# Preserve current application code for rollback; private DB and .venv stay outside this copy.
ROLLBACK_DIR="/opt/babaei-v2-rollback/${STAMP}"
install -d -o root -g root -m 0700 "$ROLLBACK_DIR"
rsync -a --delete --exclude='.venv/' --include='.env.example' --exclude='.env' --exclude='.env.*' "$APP_DIR/" "$ROLLBACK_DIR/"

rollback_update() {
  echo "Restoring previous application code..." >&2
  rsync -a --delete --exclude='.venv/' --include='.env.example' --exclude='.env' --exclude='.env.*' "$ROLLBACK_DIR/" "$APP_DIR/" || true
  chown -R root:root "$APP_DIR" || true
  "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" || true
  systemctl restart babaei-v2-bot.service babaei-v2-web.service || true
}

if ! rsync -a --delete --exclude='.venv/' --include='.env.example' --exclude='.env' --exclude='.env.*' "$TMP_DIR/source/" "$APP_DIR/"; then
  rollback_update
  exit 1
fi
chown -R root:root "$APP_DIR"
if ! "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"; then
  rollback_update
  exit 1
fi
if ! systemctl restart babaei-v2-bot.service babaei-v2-web.service; then
  rollback_update
  exit 1
fi

HEALTH_URL="https://$PUBLIC_HOST/healthz"
HEALTH_OK="false"
for attempt in $(seq 1 45); do
  if curl --fail --silent --connect-timeout 5 --max-time 10 "$HEALTH_URL" >/dev/null 2>&1; then
    HEALTH_OK="true"
    break
  fi
  sleep 2
done

if [[ "$HEALTH_OK" != "true" ]]; then
  echo "New release health check failed." >&2
  rollback_update
  exit 1
fi

echo "Babaei updated to $TAG. Database backup: $BACKUP_DIR/backup_before_${TAG}_${STAMP}.sqlite3"
