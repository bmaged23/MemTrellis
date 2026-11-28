# Tests

Offline and deterministic: no network, API key or GPU needed.

```bash
pip install -e '.[dev,server]'
pytest
```

| Folder | Covers |
|---|---|
| [`engine/`](engine/) | Background indexing |
| [`memory/`](memory/) | Short- and long-term memory, episodes, summaries, facts |
| [`retrieval/`](retrieval/) | Planner, ranking, vector search, context building |
| [`storage/`](storage/) | Ledger, outbox, migrations, budgets |
| [`security/`](security/) | Isolation, redaction, injection guard, deletion |
| [`service/`](service/) | HTTP API (skipped without the `server` extra) |
| [`integrations/`](integrations/) | Model and embedding adapters |
| [`reliability/`](reliability/) | Load, faults, backup and restore |
| [`tooling/`](tooling/) | Examples, command line, release guard, benchmark harness |
