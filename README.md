# Babaei 🐑

Babaei is a Persian-first Telegram VPN shop bot with a web administration panel.
The project is being refactored around independent panel adapters so one shop can
manage more than one Sanaei/3x-ui or Nexora panel from a single installation.

> **Status:** development build. The source now includes the multi-panel adapter
> layer, panel-aware data migrations, private installer/updaters, aggregate-only
> Owner Center, scoped advertising and persistent FSM storage. The full dependency
> suite and a migration rehearsal against a copy of the supplied legacy database have
> passed. A clean Ubuntu installation and live-panel adapter tests are still required
> before a production release is declared.

## Current design

- Telegram bot and FastAPI web admin panel.
- SQLite database stored outside the Git checkout.
- Independent `SanaeiAdapter` and `NexoraAdapter` implementations behind a common
  `PanelAdapter` contract.
- `PanelRegistry` selects a panel by a stable key. Products and orders store that
  key, so identical client names on different panels do not collide.
- Product catalog supports a destination panel, traffic quota, duration and price.
- Existing single-panel records are assigned the key `default` by migration. When
  importing an old database, configure the panel that currently owns those clients
  with the key `default`.
- Caddy is used as the HTTPS reverse proxy. Each installation adds its own site
  fragment under `/etc/caddy/sites.d/` and preserves other Caddy sites on the VPS.
  The installer does not report success unless the public HTTPS health check succeeds.
- The initial web administrator password is hashed; there is no default login.

## Supported panel configuration

Panel credentials are stored only in the private environment file created by the
installer. Never commit API tokens, bot tokens, database files or backups.

Example structure (dummy values only):

```json
[
  {
    "key": "default",
    "type": "nexora",
    "base_url": "https://panel.example",
    "api_token": "REPLACE_WITH_PRIVATE_TOKEN",
    "template_id": 2
  },
  {
    "key": "legacy",
    "type": "sanaei",
    "base_url": "https://sanaei.example",
    "base_path": "optional-panel-path",
    "api_token": "REPLACE_WITH_PRIVATE_TOKEN",
    "inbound_ids": [1],
    "flow": "",
    "sub_base_url": "https://sub.example"
  }
]
```

Rules:

- Panel keys are lowercase and at most 16 characters: `a-z`, `0-9`, `_`, `-`.
- Nexora requires a template ID.
- Sanaei requires at least one inbound ID and a subscription base URL.
- With multiple panels, set `DEFAULT_PANEL` explicitly.
- A product uses its configured panel key; custom-volume purchases use the default.
- For a legacy database without `panel_key`, use `default` for the panel that owns
  the existing clients. Do not assign `default` to a different panel.

## Installation

The installer is designed for a clean Ubuntu VPS and must be run from the root of
this repository. It creates a dedicated Linux user, a private data directory,
separate systemd services, a private environment file and a Caddy HTTPS reverse
proxy. It refuses to overwrite an existing `/opt/babaei-v2` installation or database.

```bash
sudo apt-get update && sudo apt-get install -y git && \
  git clone https://github.com/depyousi/babaei-v2.git babaei && \
  cd babaei && sudo bash install.sh
```

The installer automatically detects the VPS public IPv4 address (or accepts
an explicit domain/IP with `--host` (for example `sudo bash install.sh --host shop.example.com`)) and asks in the terminal only for the web
administrator username and password. After login, complete the Telegram bot
token, support contact, admin IDs, panel connections and optional integrations
from the Persian web administration panel. The bot service stays stopped until
the required bot and panel settings have been saved. The installer leaves the
existing firewall configuration unchanged by default.

For an intentional import of an existing SQLite database:

```bash
sudo bash install.sh --host shop.example.com --restore-db /absolute/path/to/backup.sqlite3
```

The installer checks SQLite integrity before import. It does not import a `.env`
file or any source-code archive. For a legacy single-panel database, the installer
requires the existing panel to use the key `default`.

### HTTPS requirements

For a domain, point its A/AAAA records to the VPS and allow inbound TCP ports 80
and 443. Caddy obtains and renews the certificate automatically. For a public IPv4
address, the installer configures the Let's Encrypt short-lived IP certificate
profile and verifies the certificate with a normal TLS client. IP certificates
have a much shorter validity period, so automatic renewal must remain enabled.
If the certificate cannot be issued or validated, installation exits as failed;
it does not silently fall back to a self-signed certificate.

## Tests

Run from the repository root:

```bash
python -m unittest discover -s tests -v
python -m compileall -q .
bash -n install.sh
```

Adapter tests use a fake transport and do not call a real VPN panel. Database
migration tests use synthetic legacy schemas. The GitHub Actions CI workflow installs the pinned
application dependencies, runs the test suite, compile checks and shell syntax checks. A clean
Ubuntu install/migration rehearsal is still required before production release.

## Private data and security

- `.env`, databases, customer exports, backups, receipts, private keys and
  certificates are excluded by `.gitignore`.
- The installer creates `/etc/babaei-v2/babaei.env` with restrictive permissions and
  stores the SQLite database under `/var/lib/babaei-v2`.
- Bot and web services run as the dedicated unprivileged `babaei-v2` user and bind the web app
  only to `127.0.0.1`; Caddy is the public entry point.
- The web process receives narrowly scoped permission to start, stop or restart
  only `babaei-v2-bot.service`.
- The web backup page exports only the SQLite database. It cannot extract an
  uploaded archive over application files.
- The Owner Center must receive aggregate operational metrics only; no customer
  identifiers, VPN configuration/subscription links, messages, credentials or
  payment details belong in its telemetry.

See [docs/SECURITY.md](docs/SECURITY.md), [docs/MIGRATION.md](docs/MIGRATION.md),
and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Updating an installed release

The release workflow publishes a clean source archive and SHA-256 checksum for
version tags. To check and install the latest stable release, run:

```bash
sudo bash /opt/babaei-v2/scripts/update.sh
```

The updater displays the release tag and requires an explicit `YES` confirmation.
It verifies the archive checksum, creates a private database backup, keeps a code
rollback copy, restarts the two application services and checks HTTPS health. If
health validation fails, it restores the previous application code. It does not
execute commands received from the Owner Center.

## Owner Center (separate deployment)

Owner Center is a separate FastAPI service for store-level aggregate metrics. It is
not installed on each store VPS and is not required for normal shop operation.
Deploy it on a separate central server from the repository root:

```bash
sudo bash owner_center/install.sh
```

The installer prints a one-time Owner Center admin token. Register each store on
the central server:

```bash
sudo -u babaei-owner /opt/babaei-owner/.venv/bin/python \
  /opt/babaei-owner/owner_center/register_store.py \
  --key store-01 --name "Store 01"
```

The generated store token is shown once. Enter the Owner Center HTTPS URL and that
store token in the store's private configuration. The store sends only aggregate
counts, total order value, pending-payment count, panel-type counts and software
version. New customer installations default to
`OWNER_CENTER_INSTALLATION_ROLE=customer` and `OWNER_CENTER_ADS_ENABLED=0`.
Only the owner's own installation may explicitly set the role to `owner` and
ads flag to `1`; only that installation synchronizes and displays Owner Center
campaigns. Never copy the owner's private token into customer installations. The API rejects unknown payload fields; customer IDs, usernames, emails,
VPN/subscription links, configs, messages, credentials and payment details are not
accepted. Owner Center has no remote command or release-install endpoint.

The Owner Center can be updated separately after a release with:

```bash
sudo bash /opt/babaei-owner/owner_center/update.sh
```

The aggregate dashboard is `https://OWNER_CENTER_HOST/admin` (HTTP Basic username
`owner`, password = the Owner Center admin token). The JSON endpoint `GET
/admin/summary` uses the same token as a Bearer credential. Store tokens and the
Owner Center admin token are separate.

### Advertising

- Store-level ads are created and enabled/disabled from **تبلیغات فروشگاه** in the
  store web panel. Each ad can appear in the bot, the web panel, or both.
- Owner-wide ads are managed on the central Owner Center host with
  `owner_center/manage_ads.py`; the Owner Center serves only enabled ad copy and
  HTTPS destinations to authenticated stores.
- Stores refresh the Owner Center ad cache in the background. Both sources are
  labeled separately in the bot and web panel. Ad delivery does not send user IDs,
  usernames, click histories or customer data to the advertiser/Owner Center.

Example owner-wide ad management:

```bash
sudo -u babaei-owner /opt/babaei-owner/.venv/bin/python \
  /opt/babaei-owner/owner_center/manage_ads.py add \
  --title "Owner announcement" --body "Public announcement text" \
  --url https://example.com --placement both
```

Bot conversation state is stored in the private SQLite database rather than only in
process memory. An update/restart therefore does not automatically erase an active
checkout or renewal conversation. FSM records are private and are never sent to
Owner Center; stale states are ignored after 14 days.
