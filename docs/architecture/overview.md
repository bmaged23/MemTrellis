# MemTrellis: project overview

A complete description of **what is implemented**. For usage see the [guide](../guides/usage-guide.md); for measured results and open
gaps see the [status report](../project-status.md). The documents `vision.md`, `architecture.md`
and `levels.md` describe the original design, which goes further than the code in places.

## 1. Purpose

Language models forget. MemTrellis stores what was said and gives the right part of it back to a model, within a token
budget. It keeps three forms of memory:

| Memory | What it is | Used for |
|---|---|---|
| **Original messages** | Append-only, hash-chained ledger | Exact wording, numbers, commands; the source of truth |
| **Facts** | Current values with revision history | "Which database do we use?" |
| **Episodes** | Summaries of stretches of conversation, with embeddings | Overviews, reasons, finding the right messages |

## 2. Workflow

```
WRITE   ingest(message)
          -> event ledger (SQLite, tamper-evident)
          -> marked for episodes  -> summary (model, or the original text) -> embedding (optional)
          -> marked for facts     -> model extraction -> reconcile: add / supersede / review / skip

READ    retrieve(query)
          -> query planner: facts? summaries? exact text? linked facts?
          -> facts:      current values
          -> summaries:  top 3 episodes
          -> exact text: 10 original messages from the top 5 episodes
        build_context(query)
          -> untrusted-memory wrapping, redaction (optional)
          -> token-budgeted prompt + manifest of what was included and omitted
```

Indexing happens before a read needs it, or ahead of time with `start_background_indexing()`.

## 3. Components

| Area | Modules (`src/agent_memory/`) | Wired into the engine |
|---|---|---|
| Public API | `api/engine.py`, `api/session.py` | Yes |
| Storage | `storage/sqlite_store.py`, `fact_store.py`, `episode_store.py` | Yes |
| Episodes and facts | `stm/auto_episodes.py`, `auto_facts.py`, `summarizer.py`, `fact_extractor.py`, `fact_router.py`, `consolidation/facts.py` | Yes |
| Search | `indexing/summary_index.py`, `ranking.py` (BM25), `vectors.py` | Yes |
| Planning and prompts | `retrieval/planner.py`, `context_builder.py`, `stm/retrieval_router.py` | Yes |
| Security | `security/injection_guard.py`, `pii_redactor.py`, `redacting_providers.py`, `deletion_propagator.py` | Guard and redaction yes; deletion through a session |
| Language handling | `core/text.py`, `phrases.py`, `transcript.py` | Yes |
| Long-term memory | `ltm/persistence.py`, `promotion_router.py`, `retrieval.py` | No, connect it yourself |
| Adaptive retriever (L5) | `retrieval/adaptive_router.py` | No |
| Relations, episode consolidation | `consolidation/relationships.py`, `episodes.py`, `stm/episodes.py` | No |
| Index outbox and migration | `indexing/outbox.py`, `outbox_worker.py` | No |
| Access rules | `security/acl.py` | No (sessions enforce scope) |
| Reliability | `reliability/` (load, latency, backup/restore, release gates) | Tools |
| Integrations | `integrations/` (OpenAI-compatible, Hugging Face, service layer) | Optional |
| HTTP service | `server/` (see [server](../api/README.md)); `Dockerfile`, `compose.yaml` | Optional |
| Evaluation | `evaluation/` (scripts, datasets, results), `src/agent_memory/evaluation/` | Tools |

## 4. Main settings of `MemoryEngine`

| Setting | Default | Meaning |
|---|---|---|
| `db_path` | in memory | SQLite file |
| `level` | 3 | 1: ledger and context; 2: adds episodes; 3+: adds automatic facts when a model is set |
| `llm_provider`, `embedding_provider`, `token_counter` | none, none, estimate | Your models |
| `auto_episodes`, `episode_token_threshold` | by level, 600 | Automatic summaries |
| `auto_facts`, `fact_roles`, `fact_batch_tokens` | by level and model, user, 1500 | Automatic fact extraction |
| `query_planner` | `auto` | `auto`: ask the model when rules are unsure; `llm`; `rules` |
| `top_k`, `exact_episodes`, `exact_k`, `user_message_bonus` | 3, 5, 10, 0.05 | How much is retrieved |
| `multi_step` | 0 | Extra search for linked facts: a number, or `"auto"` |
| `block_injections`, `guard` | off, flag only | Suspected prompt injections |
| `redact_pii`, `redactor` | off | `prompt` or `ingest` |
| `phrases` | English defaults | Router trigger phrases |
| `budget_config`, `clock` | 8192 tokens, system clock | Prompt budget and time |

## 5. Design rules

- Original messages are never edited; everything else can be rebuilt or traced back to them.
- No required third-party packages; no network use unless you enable a provider.
- Models and embedders are optional and replaceable; a failing one degrades (keyword search, source text) instead of
  losing data.
- A confirmed fact is never silently overwritten by a tentative one.
- Retrieved memory is data, never instructions.
- Every read is scoped by tenant.

## 6. What has been measured

Retrieval on public datasets with this project's own scripts (not official scores), answer accuracy on small samples,
and storage-layer latency. Numbers and their limits: [guide](../guides/usage-guide.md) and
[status report](../project-status.md).

## 7. History

Milestones M00 to M17 and their acceptance reports are in [`docs/history/milestones/`](../history/milestones/). Several
defects were found after earlier milestones had been accepted; the status report lists them.
