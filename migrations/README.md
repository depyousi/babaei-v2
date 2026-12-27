# Database migrations

`migration_001_multi_panel.py` adds panel ownership to orders and pending
payments, allows per-panel free trials and reminders, adds an optional product
reference to orders, and creates the `service_products` catalog.

Historical single-panel records are assigned to `default` so their ownership can
be preserved. When importing an old database, the panel that currently owns those
clients must be configured with key `default`.

The migration is idempotent and transactional. It has been exercised against
synthetic legacy schemas and against a copy of the supplied legacy database. Always
take a fresh backup before any production cutover.

`migration_002_ads.py` creates isolated store-advertisement and Owner Center ad-cache
tables; it does not touch customer or payment rows.

`migration_003_fsm.py` adds private persistent FSM storage so active bot flows can
survive service restarts. The application ignores states older than 14 days and
prunes old rows after 30 days.
