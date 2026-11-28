# M14 Acceptance Report — Benchmark Adapters

| Field | Value |
|-------|-------|
| **Status** | ✅ ACCEPTED |
| **Commit** | `1bf7ad8` |
| **Date** | 2026-11-23 |
| **Tests** | 54 passed / 0 failed (4 new) |

## Components Delivered

### `src/agent_memory/evaluation/benchmark_harness.py`

**Protocol & Types**
- `BenchmarkAdapter` — `runtime_checkable` Protocol with `load_cases()`, `run_pipeline()`, `score()`
- `BenchmarkCase` — structured case with `conversation`, `expected_facts`, `expected_retrievals`
- `BenchmarkResult` — per-case scores: extraction F1, retrieval Recall@K, context fidelity, hallucination rate, latency
- `BenchmarkReport` — aggregated report with `pass_rate` and per-case list

**Scoring Utilities**
- `_f1(predicted, expected)` — micro F1 over string token sets
- `_recall_at_k(retrieved, expected, k=5)` — fraction of expected IDs in top-k
- `_hallucination_rate(context, expected_facts)` — sentence-level unsupported fraction

**Adapters**
- `MemoryCaseBenchAdapter` — loads TIME-01/REL-01/MS-01 from `case_bench.py`; runs keyword pipeline offline; `run_all()` → `BenchmarkReport`
- `LongMemEvalAdapter` — CI-safe stub (no network); satisfies `BenchmarkAdapter` protocol
- `MemoryAgentBenchAdapter` — CI-safe stub (no network); satisfies `BenchmarkAdapter` protocol

## Test Cases

| Test | Result |
|------|--------|
| `test_scoring_utilities` | ✅ PASS |
| `test_memory_case_bench_adapter` | ✅ PASS |
| `test_adapter_protocol_compliance` | ✅ PASS |
| `test_custom_fixtures_and_thresholds` | ✅ PASS |
