# MemTrellis

A modular memory layer for AI agents: an append-only, hash-chained event ledger with structured facts,
episode summaries, long-term memory and adaptive retrieval on top. Pure Python, zero runtime dependencies
(SQLite from the standard library), provider-neutral, and fully usable offline.

> **Status: alpha (`0.1.0.dev0`).** Everything runs against fake/mock providers. There is **no shipped adapter for a
> real LLM or embedding service**, and **no public benchmark scores** (see [Benchmarks](#benchmarks)).
> The API may change before 1.0.

## Install

```bash
pip install .            # from a checkout; not yet published to PyPI
python -m agent_memory smoke
```

## 5-minute quickstart

```python
import asyncio
from agent_memory.api.engine import MemoryEngine

engine = MemoryEngine(db_path="memory.db")          # ":memory:" for tests
engine.ingest("acme", "alice", "conv-1", "user", "We deploy billing to PostgreSQL 16.")

messages, manifest = asyncio.run(engine.build_context("acme", "conv-1", query="what database?"))
print(manifest.used_tokens, "/", manifest.total_budget)   # context is always token-bounded
```

Runnable examples (all offline): [`examples/l1_core_stm.py`](examples/l1_core_stm.py),
[`examples/l3_semantic_facts.py`](examples/l3_semantic_facts.py),
[`examples/l5_adaptive_retrieval.py`](examples/l5_adaptive_retrieval.py). More in [`docs/guide.md`](docs/guide.md).

## What you get

| Level | Capability | Needs a model? |
|-------|-----------|----------------|
| L1 | Exact turn ledger, tamper-evident hash chain, bounded context | No |
| L2 | Episode boundaries and summaries | Summarizer (fake provided) |
| L3 | Fact extraction, reconcile (`ADD`/`SUPERSEDE`/`REVIEW`/`SKIP`), as-of queries | Extractor (fake provided) |
| L4 | Relations, durable cross-conversation LTM, project scopes | Optional embeddings |
| L5 | Fast-path / hybrid / evidence escalation, abstention, counterfactual traces | Optional embeddings |

Security is not optional: tenant isolation on every read, PII redaction, prompt-injection guard, and deletion that
cascades through facts, LTM, outbox and indexes with canary verification. See [`docs/threat-model.md`](docs/threat-model.md).

## Bring your own provider

`LLMProvider`, `EmbeddingProvider` and `TokenCounter` are `typing.Protocol`s in `agent_memory.core.protocols`.
Implement them for your vendor; the test suite never needs network access or API keys.
`MemoryEngine(llm_provider=..., embedding_provider=...)` - **both optional**: without an embedder, search is lexical.
See [Embeddings are optional](docs/guide.md#10-embeddings-are-optional) (recommended model: `Qwen3-Embedding-0.6B`).

## Known limits (measured, see `reports/milestones/M15-acceptance-report.md`)

- Prefer **one process per worker**. Threads sharing one interpreter degraded sharply in our measurements
  (write p50 0.11 ms with 1 thread vs 8.5 ms with 8).
- The exact-evidence (D3) fallback is a linear scan: ~22 ms p95 at 10k turns.
- Search projections are in-memory and rebuilt from the ledger after restart.

## Benchmarks

Retrieval on LongMemEval-S (470 questions, own scorer, retrieval only): see
[the guide](docs/guide.md#longmemeval-s-cleaned-session-retrieval-470-answerable-questions). No answer-accuracy scores yet.

`agent_memory.evaluation` contains the harness and an offline first-party fixture suite (MemoryCaseBench).
The library's LongMemEval and MemoryAgentBench adapter classes are still **stubs**; the retrieval numbers come from
`scripts/eval_longmemeval.py`, and MemoryAgentBench has not been run. Reproduce what exists with `pytest` and
`python scripts/run_m15_certification.py` (latency/recovery numbers for the storage layer on the stated hardware only).

## Development

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
pytest                                  # fully offline
python scripts/check_licenses.py        # no runtime dependencies, license metadata consistent
```

See [CHANGELOG.md](CHANGELOG.md), [docs/operator-playbook.md](docs/operator-playbook.md) and
[docs/migration.md](docs/migration.md). MIT licensed.
