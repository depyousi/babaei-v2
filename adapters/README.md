# Panel adapter layer

The first isolated implementation of the common panel contract. It is intentionally
not wired into the production bot/web panel yet.

- `SanaeiAdapter`: 3x-ui/Sanaei API mapping.
- `NexoraAdapter`: Nexora API mapping.
- `PanelRegistry`: selects a configured adapter by explicit name, with an optional default.
- `AiohttpTransport`: shared HTTP transport; TLS verification is not disabled.

The bot and web panel must pass a panel key (or use the configured default) through
service/order records before this registry is integrated. Do not select a panel from
untrusted request parameters without checking that the key belongs to the store.

Run the isolated tests from the project root:

```bash
python -m unittest discover -s tests -v
```

Tests use an in-memory fake transport. They do not connect to any panel.
