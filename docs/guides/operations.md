# Operator playbook

## Deployment shape
One process per worker, each with its own SQLite file or its own engine. M15 measured severe degradation when 4-8
threads shared one interpreter (see `docs/history/milestones/M15-reliability.md`). Multi-process writers on one file
were **not** tested.

## Backup and restore
```python
from agent_memory.reliability import backup_database, restore_and_verify
backup_database("memory.db", "backup.db")              # online-consistent
report = restore_and_verify("backup.db", "restored.db", tenant, conv, deleted_ids, expected_events=N)
assert report.ok
```
**Deletions after the last backup are lost on restore** (the report flags them as `resurrected_event_ids`).
Re-apply your deletion log to a restored database before serving traffic.

## Health checks
`python -m agent_memory smoke` (self-check); `verify_integrity(tenant, conv)` per conversation; outbox `dead_letter`
rows need attention (cancelled-by-deletion jobs also land there with `last_error='cancelled: memory deleted'`).

## After a restart
With a file database, facts, episodes, embeddings and extraction progress are reloaded automatically; original text is
read from the ledger. New messages are indexed and extracted after the conversation receives another message, or when
you call `close_episodes` / `extract_facts` for it. The outbox worker's projections and the adaptive retriever's
raw-message index are in memory and must be rebuilt.

## Models, cost and limits
A configured model is used for fact extraction, summaries and unsure query planning. Cap spend with `BudgetTriplet`,
or disable parts with `auto_facts=False`, `query_planner="rules"`. When a provider is unavailable or rate limited,
turns stay pending for extraction; summaries fall back to the original text (and are not rewritten later).

## Capacity notes
Measured on 2026-11-27, **before automatic indexing and extraction**, on one 12-CPU WSL2 machine with fake providers: ~0.12 ms write p50, D3 retrieval ~22 ms p95 at 10k turns,
linear in history length. Budget your own hardware by running `evaluation/scripts/storage_performance.py`.
