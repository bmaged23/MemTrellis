# M15 Acceptance Report — Reliability, Performance and Stress Certification

> **Update 2026-11-28:** this report describes 2026-11-27. Current state: [project-status.md](../../project-status.md).

| Field | Value |
|-------|-------|
| **Status** | ✅ ACCEPTED (with documented constraints — see below) |
| **Commit** | uncommitted working tree at time of writing (base `dcdac15`) |
| **Date** | 2026-11-27 |
| **Tests** | 70 passed at M15 completion (85 after M16/M17) / 0 failed (12 new in `tests/reliability/test_recovery_and_gates.py`, 4 pre-existing M15 stress tests) |
| **Raw evidence** | `evaluation/results/performance/storage-load-and-recovery.json` (regenerate: `python3 evaluation/scripts/storage_performance.py`) |

## Defects found and fixed during M15

1. **M13 deletion propagation never worked against real stores.** `DeletionPropagator` called
   `tombstone`, `exists`, `get_superseding_chain`, `cancel_by_memory_id`, `remove` and `LTMStore.delete`,
   none of which existed on the real classes; M13 tests passed only because they used stubs. Implemented all of
   them and added a real-store test (`test_deletion_propagation_against_real_stores_leaves_no_residue`).
2. **`verify_integrity` silently checked only the first 10,000 events**, so tampering past that point in a
   long conversation was undetectable. It now pages through the full conversation and also checks ordinal contiguity
   (`test_verify_integrity_covers_more_than_one_page`).
3. `get_fact_as_of` could serve tombstoned facts; it now excludes them.

## Delivered (`src/agent_memory/reliability/`)

- `profiling.py` — nearest-rank p50/p95/p99 recorder, hardware descriptor.
- `load.py` — load tiers: single conversation, concurrent tenants, large tool outputs; checks ordinals, hash chain, bounded context.
- `recovery.py` — online SQLite backup, restore, canonical replay, tombstone-survival and reindex-resurrection check.
- `gates.py` — G0–G7 evaluated from collected evidence; no evidence ⇒ `DEFERRED`, never `PASS`.

## Measured results (this machine only)

Hardware: Linux 6.18 WSL2, x86_64, 12 logical CPUs, ~11.7 GB RAM, Python 3.14.4, in-memory SQLite, fake providers.
Latencies are ms. Fake embedding/LLM providers are used, so **these numbers measure the storage/routing layer, not any model**.

| Tier | Write p50/p95/p99 | Replay(50) p95 | Retrieve p95 | Peak mem (tracemalloc) |
|------|-------------------|----------------|--------------|------------------------|
| 100 turns | 0.12 / 0.19 / 0.29 | 1.05 | 0.66 | 0.4 MB |
| 1k turns | 0.12 / 0.16 / 0.22 | 1.05 | 2.5 | 3.2 MB |
| 10k turns | 0.12 / 0.15 / 0.18 | 1.4 | 21.7 | 21 MB |
| 8 tenants × 500 (threads) | 8.5 / 10.9 / 12.0 | 449 | 12.3 | 11 MB |
| 200 × 64 KB tool outputs | 0.42 / 0.71 / 1.08 | 2.4 | 40.3 | 37 MB |

Recovery drill (2,000 events, 21 tombstones): backup 2.1 ms, restore 1.4 ms, canonical replay + reindex 92 ms;
all 2,000 events restored, hash chain valid, 21/21 tombstones survive, 0 resurrected after reindex.
Cross-tenant canary matrix: 30 probes, 0 leaks (positive control confirms owners can see their own canaries).

## Gates

| Gate | Status | Evidence |
|------|--------|----------|
| G0 safety | PASS | 0/30 cross-tenant leaks; real-store deletion residue 0 |
| G1 integrity | PASS | crash/restart without close loses 0 acknowledged writes; idempotent replay; backup/restore verified |
| G2–G5 | DEFERRED | need dataset-backed evaluation (M16 report); not claimed |
| G6 efficiency | PASS (limited) | context ≤ budget in every tier (1,500–1,700 / 8,192 tokens); p95 reported but **no latency budget was declared**, so none was judged |
| G7 packaging | PARTIAL → evidenced in M16 report | fresh-venv wheel install + SBOM check done; lint/type/multi-Python not run |

G0/G1 deletion and replay evidence in the certification script is derived from the regression suite's exit code, not separately instrumented.

## Known constraints (published, not fixed)

- **In-process thread concurrency degrades sharply**: write p50 0.11 ms (1 thread) → 0.48 → 3.6 → 8.5 ms (2/4/8 threads); replay p50 0.95 → 371 ms.
  Eight *separate processes* stay at ≈0.12–0.25 ms. Root cause not established (not `tracemalloc`, not the GIL switch interval). Recommended deployment: one process per worker.
- **D3 exact-evidence fallback is an O(n) scan** over indexed events (retrieve p95 ≈ 22 ms at 10k turns, ≈ 40 ms with 64 KB payloads). Acceptable now; needs an FTS index before ~100k-turn conversations.
- `OutboxWorker` and `DualEpisodeIndex` are in-memory projections: after restart they must be rebuilt from the ledger (the replay path is tested).
- Disk-full is simulated with an aborting trigger, not a real full filesystem. Embedding-provider crash/retry is covered by `test_stress_and_faults.py`.
- No multi-process writer contention test against one shared database file was run.

## Next milestone readiness

M16 may start. It must supply G7 evidence and the dataset-backed gates, or leave them DEFERRED.
