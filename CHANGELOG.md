# Changelog

All notable changes. Format: Keep a Changelog; versions follow SemVer once 1.0 ships.

## [Unreleased]

### Changed
- Reorganized the repository with descriptive names (`evaluation/`, `tools/`, grouped tests and docs); new README with
  animated diagrams and section guides.

### Added
- Releases also push the image to Docker Hub (needs the `DOCKERHUB_TOKEN` secret).

## [0.1.0] - 2026-11-28

First release. Alpha: the API may change before 1.0.

Current state and open gaps: `docs/project-status.md`.

### Added
- Release workflow: a version tag publishes a GitHub Release and a container image after CI passes.
- M00-M14: architecture freeze, canonical hash-chained event ledger, L1 STM, episodes and summaries, fact extraction and
  reconciliation, STM/LTM routers, LTM persistence and retrieval, adaptive retrieval (L5), index outbox and migrations,
  security (tenant ACL, PII, injection guard, deletion propagation), benchmark harness with offline MemoryCaseBench.
- M15: `agent_memory.reliability` (load tiers, latency percentiles, backup/restore drill, G0-G7 gate evaluator) and
  `evaluation/scripts/storage_performance.py`.
- M16: `python -m agent_memory {version,smoke}`, runnable L1/L3/L5 examples, guide, operator playbook, migration guide,
  CI workflow, license check, `py.typed`.
- M17 (optional, stdlib-only): OpenAI-compatible providers with enforced budget triplet, framework-neutral service and chat-history adapters in `agent_memory.integrations`.

### Added
- Optional HTTP service (`memtrellis[server]`, `python -m agent_memory.server`) with per-tenant API keys, Docker image and
  compose file.

### Changed
- `multi_step="auto"`: the query planner decides per question whether to search again for linked facts.
- Faster similarity search (numpy used when installed; optional extra `fast`); vectors saved in batches.
- Optional multi-step retrieval for linked facts (`multi_step`, off by default).
- `QueryBudget` limits are enforced when a budget is passed to `AdaptiveRetriever`.
- The index outbox is separated by tenant.
- Lint line length is 120; CI runs `ruff` and `mypy`.
- Facts are extracted automatically when a model is configured (`auto_facts`, `fact_roles`, `fact_batch_tokens`).
- Text sent for summarizing and extraction is marked untrusted and cannot imitate other turns.
- Retrieved memory is sent as an untrusted user-role message (never as a system instruction); optional PII redaction,
  injection blocking, and scoped `engine.session(...)` handles.
- The Qwen query instruction is applied only to Qwen3 embedding models.
- Exact-text retrieval now returns up to 10 messages from the top 5 episodes (was 5 from 3) and prefers user messages
  slightly (`exact_k`, `exact_episodes`, `user_message_bonus`).
- Model-free search is now BM25 (replaces word overlap). Optional hybrid BM25 + embedding ordering, off by default.
- `query_planner="auto"` asks the model only when the phrase rules are unsure; `"llm"` asks nearly always.
- Optional background indexing (`start_background_indexing`) keeps summarizing and embedding out of searches.
- Retrieval is planned per query (facts / summaries / exact original messages), by the LLM when configured.
- Episodes and embeddings are persisted and reloaded after a restart.
- Level 2+ engines create, summarize and index episodes automatically (`close_episodes`, `auto_episodes=False` to disable).
- Record IDs are unique per tenant; engine event IDs include the tenant.
- Embeddings are optional: `MemoryEngine` no longer defaults to a fake embedder (`None` = lexical search); a failing
  embedder degrades to lexical search. `MemoryEngine(llm_provider=...)` accepts any `LLMProvider`.

### Fixed
- The adaptive retriever returned a message once per matching query word.
- A job cancelled by deletion could still be completed, and its projection stored, by a worker already processing it.
- Episode chunking called custom token counters without the required `model` argument.
- The fact router skipped sentences in scripts without spaces; fact keys lost combining marks.
- Text in scripts without spaces counted as ~1 token and matched nothing in keyword search; non-ASCII text was matched
  case-sensitively.
- The injection guard could be escaped by writing its closing tag, and blocked ordinary text containing "system:".
- Nine-digit IDs were redacted as social security numbers.
- The engine stamped every message with a fixed test date; it now uses the real UTC clock (`ingest(created_at=...)` for
  imported history). Retrieved original messages show their date and speaker.
- `build_context` used the oldest 100 messages of a long conversation, and dropped the newest ones when over budget.
  It now keeps the newest contiguous turns. `ChatMessageHistory.clear` removes histories of any length.
- Two tenants storing the same fact, episode or idempotency key no longer collide.
- A delete request from one tenant could remove another tenant's entry from the search index.
- Deleting an event now also removes episode summaries that cite it.
- Deletion propagation was only exercised against test stubs; the real stores now implement the methods it calls.
- `verify_integrity` silently stopped after 10,000 events; it now checks the whole conversation and ordinal contiguity.
- `get_fact_as_of` could return tombstoned facts.
- Engine crashed with `IntegrityError` when a tentative proposal contradicted a confirmed fact (REVIEW path) or a
  candidate claim was re-asserted; revisions are now allocated collision-free.
