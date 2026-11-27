# M12 Acceptance Report — Index Synchronisation & Embedding Migrations

| Field | Value |
|-------|-------|
| **Status** | ✅ ACCEPTED |
| **Commit** | `257ee4b` |
| **Date** | 2026-11-23 |
| **Tests** | 46 passed / 0 failed (3 new) |

## Components Delivered

### `src/agent_memory/indexing/outbox.py` — `TransactionalOutbox`
- SQLite-backed `index_outbox` table with `job_id`, `memory_id`, `memory_type`, `projection_name`, `target_version`, `state`, `attempts`, `max_attempts`, `last_error`
- `enqueue()` — idempotent insert, returns `OutboxJob(state='pending')`
- `claim_pending(limit)` — atomically transitions rows to `state='processing'` and returns updated job objects
- `mark_completed(job_id)` — sets `state='completed'`
- `mark_failed(job_id, error_msg)` — increments attempts; promotes to `'dead_letter'` when `attempts >= max_attempts`, else resets to `'pending'`

### `src/agent_memory/indexing/outbox_worker.py` — `OutboxWorker` + `EmbeddingMigrationEngine`
- **`OutboxWorker`**: processes claimed jobs, skips stale writes where `job.target_version < current_index_version`, delegates embedding generation to `EmbeddingProvider`
- **`EmbeddingMigrationEngine`**: dual-index backfill (old + new projection in parallel), `verify_and_cutover()` enforces parity threshold before atomically switching the active projection name

## Test Cases

| Test | Result |
|------|--------|
| `test_outbox_lifecycle_and_dead_letter` | ✅ PASS |
| `test_outbox_worker_and_stale_protection` | ✅ PASS |
| `test_embedding_migration_and_cutover` | ✅ PASS |

## Fix Applied
`claim_pending()` was returning jobs with `state='pending'` even after updating the DB to `'processing'`. Fixed by mutating `j.state = "processing"` on each returned `OutboxJob`.
