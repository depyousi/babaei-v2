# Database migration notes

The first multi-panel migration is `migrations/migration_001_multi_panel.py`.
It is additive and idempotent:

- Adds `panel_key` to orders and pending payments, defaulting historical rows to
  `default`.
- Adds `product_id` to orders.
- Rebuilds free-trial and reminder tables so their uniqueness includes the panel
  key; historical records are retained under `default`.
- Creates `service_products`, which maps each product to a panel key.

## Importing an old single-panel database

1. Create a fresh SQLite backup from the source server while the bot is stopped or
   after using SQLite's online backup API.
2. Verify `PRAGMA integrity_check` returns `ok`.
3. Run the new installer with `--restore-db /absolute/path/to/backup.sqlite3`.
4. During setup, assign the key `default` to the panel that currently owns the old
   clients. The installer enforces this key for legacy schemas.
5. Start the new instance in parallel and validate representative accounts,
   subscriptions, renewals, wallet balances, discounts, referrals and pending
   payments before switching production traffic.

Never use an uploaded historical database as a substitute for a fresh backup of
live data. The migration code has not been run against the production VPS.

`migration_002_ads.py` creates separate tables for store-managed advertisements and
the cached Owner Center ad feed. It does not modify existing customer, wallet,
order or payment records.

`migration_003_fsm.py` adds a private SQLite-backed FSM table. Bot conversation
state/data can now survive service restarts and releases; stale states are ignored
after 14 days and old rows are pruned after 30 days.
