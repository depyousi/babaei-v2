#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$EUID" -ne 0 || $# -ne 2 ]]; then
  echo "Usage: sudo bash install_caddy_site.sh SITE_NAME SITE_CONFIG_FILE" >&2
  exit 2
fi
NAME="$1"
SOURCE_CONFIG="$2"
if [[ ! "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,40}$ || ! -f "$SOURCE_CONFIG" ]]; then
  echo "Invalid Caddy site name or missing site config." >&2
  exit 1
fi
CADDYFILE="/etc/caddy/Caddyfile"
SITE_DIR="/etc/caddy/sites.d"
SITE_FILE="$SITE_DIR/$NAME.caddy"
if [[ -e "$SITE_FILE" ]]; then
  echo "Caddy site file already exists: $SITE_FILE" >&2
  exit 1
fi
install -d -o root -g root -m 0755 "$SITE_DIR"
BACKUP="$(mktemp /tmp/caddyfile-backup.XXXXXX)"
HAD_CADDYFILE=false
if [[ -f "$CADDYFILE" ]]; then
  cp -a "$CADDYFILE" "$BACKUP"
  HAD_CADDYFILE=true
else
  printf 'import /etc/caddy/sites.d/*.caddy\n' > "$CADDYFILE"
fi
if ! grep -Eq '^[[:space:]]*import[[:space:]].*sites\.d/.*\.caddy' "$CADDYFILE"; then
  printf '\nimport /etc/caddy/sites.d/*.caddy\n' >> "$CADDYFILE"
fi
install -o root -g root -m 0644 "$SOURCE_CONFIG" "$SITE_FILE"
if ! caddy validate --config "$CADDYFILE"; then
  rm -f "$SITE_FILE"
  if [[ "$HAD_CADDYFILE" == "true" ]]; then cp -a "$BACKUP" "$CADDYFILE"; else rm -f "$CADDYFILE"; fi
  rm -f "$BACKUP"
  echo "Caddy configuration was not changed because validation failed." >&2
  exit 1
fi
rm -f "$BACKUP"
echo "Installed Caddy site: $SITE_FILE"
