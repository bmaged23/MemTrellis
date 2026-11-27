# Operator playbook

## Deployment shape
One process per worker, each with its own SQLite file or its own engine. M15 measured severe degradation when 4-8
threads shared one interpreter (see `reports/milestones/M15-acceptance-report.md`). Multi-process writers on one file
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
With a file database, episodes and embeddings are reloaded automatically; exact text is read from the ledger.
Legacy `retrieve` paths no longer need a manual re-index.

## Capacity notes
Measured on one 12-CPU WSL2 machine with fake providers: ~0.12 ms write p50, D3 retrieval ~22 ms p95 at 10k turns,
linear in history length. Budget your own hardware by running `scripts/run_m15_certification.py`.
