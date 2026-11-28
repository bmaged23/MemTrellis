# MemTrellis

[![ci](https://github.com/bmaged23/MemTrellis/actions/workflows/ci.yml/badge.svg)](https://github.com/bmaged23/MemTrellis/actions/workflows/ci.yml)

A memory layer for AI agents. It keeps every message in an append-only, hash-chained ledger and builds on it:
structured facts, episode summaries, exact-text retrieval and token-bounded prompts. Plain Python with **no required
dependencies** (SQLite from the standard library), works with any language or embedding model through small interfaces,
and runs fully offline.

> **Status: alpha (`0.1.0.dev0`).** The API may change before 1.0. Real models have been tried in small live tests
> (Groq chat models, a local Qwen embedding model); the automated tests use stand-ins only.
> Current state and open gaps: [`reports/milestones/STATUS-2026-11-28.md`](reports/milestones/STATUS-2026-11-28.md).

## Install

```bash
pip install .            # from a checkout; not published to PyPI
pip install '.[hf]'      # optional: local Hugging Face embedding models
python -m agent_memory smoke
```

## Quickstart (offline, no model)

```python
import asyncio
from agent_memory.api.engine import MemoryEngine

async def main():
    engine = MemoryEngine(db_path="memory.db")          # ":memory:" for tests
    engine.ingest("acme", "alice", "conv-1", "user", "We deploy billing to PostgreSQL 16.")
    await engine.close_episodes("acme")                 # index the last partial episode
    messages, manifest = await engine.build_context("acme", "conv-2", query="what exactly did I say about billing?")
    print(messages, manifest.used_tokens, "/", manifest.total_budget)
    engine.close()

asyncio.run(main())
```

## With models

```python
from agent_memory.api.engine import MemoryEngine
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings
from agent_memory.integrations.openai_compat import BudgetTriplet, OpenAICompatibleLLM

llm = OpenAICompatibleLLM("https://api.groq.com/openai/v1", "qwen/qwen3.8-27b", API_KEY,
                          BudgetTriplet(max_requests=1000, max_tokens=500_000, max_estimated_spend_usd=5.0),
                          enabled=True)                  # cloud calls are off unless you enable them
engine = MemoryEngine(db_path="memory.db", llm_provider=llm, embedding_provider=HuggingFaceEmbeddings())
```

With a model, facts and summaries are produced automatically (**this spends tokens**). Any object implementing
`LLMProvider`, `EmbeddingProvider` or `TokenCounter` (`agent_memory.core.protocols`) works.

## Run as a service (Docker)

```bash
cp .env.example .env      # set MEMTRELLIS_API_KEYS=<24+ char key>:<tenant>
docker compose up --build # http://127.0.0.1:8000
```

A web API for any language; server-to-server only, one worker, bring your own TLS. See [docs/server.md](docs/server.md).

## What happens automatically

| You call | The engine does |
|---|---|
| `ingest` | Stores the message; marks it for indexing and (with a model) fact extraction |
| `retrieve` / `build_context` | Chooses facts, summaries or original messages; builds a prompt within the token budget |
| `start_background_indexing` | Summarizes, embeds and extracts as messages arrive (async applications) |
| `session(tenant, user, project)` | Returns a handle locked to that scope; its `delete_event` also removes derived data |

| Needed | Without a model | With a model / embedder |
|---|---|---|
| Search | BM25 keyword ranking | Embedding similarity |
| Summaries | The original text | Written by the model |
| Facts | You commit them yourself | Extracted automatically |
| Choosing what to retrieve | Phrase rules (English by default, configurable) | Model decides when rules are unsure |

**You connect these yourself:** the long-term store and promotion router, the adaptive (L5) retriever, relations, the
index outbox and worker, and backups.

## Security

Retrieved memory is sent as escaped, **untrusted data**, never as a system instruction. Suspected injections are
flagged (blocking optional). Personal-data redaction is optional (`redact_pii`). Every read is scoped by tenant.
Injection and personal-data patterns are limited (mostly English and US formats) and are not a complete defense;
authentication is your application's job. Details: [guide, Security](docs/guide.md#8-security).

## Measured results

Own scripts and scorers; **none of these are official benchmark scores**. Details in [the guide](docs/guide.md).

| Test | Result |
|---|---|
| LongMemEval-S: all correct sessions in top 5 (470 questions) | BM25 81.9%, embeddings 92.1% |
| LongMemEval-S: all evidence messages selected (278 held-out) | 84.9% with default settings |
| LongMemEval-S: answers from original messages (44 questions) | 39 correct (89%); small sample |
| MemoryAgentBench conflict facts: answer text in top 20 (retrieval only) | one-step 100%; multi-step 56% to 17% as facts grow from 455 to 18,332 |

Embeddings: `Qwen3-Embedding-0.6B`; answers: `qwen3.8-27b`, judged by another model. Summary-based answering has not
been measured. The library's `LongMemEval` / `MemoryAgentBench` adapter classes are still stubs; the numbers come from
`scripts/`.

## Known limits

- Prefer **one process per worker**: threads sharing one interpreter degraded sharply in measurements.
- Search compares the query with every stored vector: about 40 ms at 10,000 items with `numpy` (`.[fast]`), about
  275 ms without it. There is no approximate-nearest-neighbour index.
- Questions that need chains of facts retrieve poorly by default. `multi_step=1` helps them (32.5% to 51%) but hurts
  ordinary conversation questions (84.9% to 76.3%), so it is opt-in. `multi_step="auto"` lets the model planner decide per question (linked facts 38.8% to 49.4%,
  conversations 84.9% to 83.7%) ([details](docs/guide.md#questions-that-need-linked-facts-multi_step)).
- Pre-1.0: no schema migration tool ([migration notes](docs/migration.md)).

## Development

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
pytest                                   # offline, no credentials
ruff check . && mypy src --python-version 3.10 --ignore-missing-imports
python scripts/check_licenses.py
```

[Project overview](docs/project-overview.md) · [Guide](docs/guide.md) · [HTTP service](docs/server.md) · [Releasing](docs/releasing.md) · [Operator playbook](docs/operator-playbook.md) · [Changelog](CHANGELOG.md) · [Third-party notices](NOTICE.md) · MIT licensed.
