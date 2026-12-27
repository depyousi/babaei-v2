# Architecture

```text
Telegram Bot ─┐
              ├── Application services ── PanelRegistry ── SanaeiAdapter ── Sanaei API
Web Admin ────┘                                      └── NexoraAdapter ── Nexora API

                         SQLite (private state)
                         Caddy (public HTTPS)
                         Owner Center (aggregate-only telemetry; separate trust boundary)
```

## Panel ownership

A panel connection has a stable key independent of its vendor type. Orders,
pending payments, free trials and reminders carry that key. Service callbacks
include both panel key and client name. This prevents a client name collision on
two different panels from routing a renewal or link change to the wrong server.

Products also carry a panel key. The product selected at checkout determines the
adapter used to provision the client. A custom-volume purchase uses the configured
default panel.

## Adapter contract

`PanelAdapter` defines client lookup, create, add, update, delete, renewal, link
rotation and subscription URL operations. Adapter implementations normalize
vendor-specific payloads to a common client record. `AiohttpTransport` centralizes
HTTP timeouts, safe retry policy and error sanitization while leaving TLS
verification enabled.

## Deployment

The installer keeps source code in `/opt/babaei-v2`, private configuration in
`/etc/babaei-v2`, and database/backups in `/var/lib/babaei-v2`. Bot and web panel are
separate systemd units under the `babaei` account. Caddy handles public HTTPS and
proxies only to `127.0.0.1:8080`.

## Owner Center trust boundary

Owner Center is deployed separately from store instances. Store-side telemetry
queries only aggregate SQL counts/sums and configured panel-type counts. The
payload schema forbids additional fields. Central storage keeps only one aggregate
snapshot per report and a pseudonymous store key; it has no API to query customer
rows, service links, configs, messages or payment details. It also has no endpoint
for executing commands or installing releases.

## Advertising scopes

Store advertisements are stored in the store's own SQLite database and managed by
that store's administrator. Owner-wide advertisements are managed on the separate
Owner Center host and are synchronized as public copy plus HTTPS destination URLs.
The bot and web panel label the two sources separately. Advertisement delivery is
not personalized and does not transmit user identifiers, messages, subscription
links, click histories or payment details.
