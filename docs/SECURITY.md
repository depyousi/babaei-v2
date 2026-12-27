# Security policy and release checklist

## Secrets and customer data

Never commit `.env`, bot tokens, panel API tokens, admin passwords, SQLite files,
customer exports, receipts, backups, TLS private keys or server-specific settings.
The public repository contains code and dummy examples only.

The installer writes private settings to `/etc/babaei-v2/babaei.env` and uses a
PBKDF2-SHA256 password hash for the initial web administrator. There is no
hard-coded username/password fallback.

- The installer does not enable or reset UFW by default; existing firewall rules are preserved. Administrators must explicitly review required ports before changing firewall policy.\n\n## Runtime boundaries

- Bot and web services run as the dedicated unprivileged `babaei-v2` account.
- The web server binds to loopback; Caddy is the only public HTTP(S) entry point.
- The web process may control only the dedicated bot systemd unit via a narrow
  sudoers policy.
- Panel TLS verification remains enabled. API response bodies and exception
  strings are not returned to customers.
- Session cookies are HttpOnly, Secure and SameSite=Lax. Authenticated POST forms
  carry a per-session CSRF token.
- Logout is POST-only.
- Web backups contain only the database. Archive extraction and code restore are
  not exposed through the web panel.

## Continuous integration

The `.github/workflows/ci.yml` workflow runs on pushes and pull requests. It installs the pinned runtime dependencies, runs the unittest suite, compiles Python sources and checks installer/update shell syntax. A passing CI run does not replace a clean Ubuntu installation rehearsal, live-panel adapter tests or a real-database migration rehearsal.

## Before each public release

1. Run unit tests, compile checks and template parsing.
2. Run adapter tests against mocked responses for every mutating endpoint.
3. Run a clean installation in an isolated Ubuntu VM.
4. Verify valid HTTPS with certificate-chain validation for both domain and IPv4
   modes; verify automatic renewal configuration.
5. Test migration on a copy of a real-schema database and compare row counts and
   logical relationships before/after.
6. Confirm no secrets, private data, generated backups, or server certificates are
   present in the Git diff.
7. Verify Owner Center telemetry contains only approved aggregate metrics.
8. Create a release checksum and test the updater against that release artifact.

## Release updates

Updates are sourced only from the latest stable GitHub Release for the configured
repository. The updater verifies the release archive's SHA-256 checksum, asks the
local administrator to type `YES`, backs up the database, and keeps a rollback copy
of the previous application code. Owner Center notifications may indicate that an
update is available, but Owner Center cannot execute shell commands or install a
release on a store server.
