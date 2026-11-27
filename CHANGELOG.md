# Changelog

All notable changes. Format: Keep a Changelog; versions follow SemVer once 1.0 ships.

## [0.1.0.dev0] - Unreleased

### Added
- M00-M14: architecture freeze, canonical hash-chained event ledger, L1 STM, episodes and summaries, fact extraction and
  reconciliation, STM/LTM routers, LTM persistence and retrieval, adaptive retrieval (L5), index outbox and migrations,
  security (tenant ACL, PII, injection guard, deletion propagation), benchmark harness with offline MemoryCaseBench.
- M15: `agent_memory.reliability` (load tiers, latency percentiles, backup/restore drill, G0-G7 gate evaluator) and
  `scripts/run_m15_certification.py`.
- M16: `python -m agent_memory {version,smoke}`, runnable L1/L3/L5 examples, guide, operator playbook, migration guide,
  CI workflow, license check, `py.typed`.
- M17 (optional, stdlib-only): OpenAI-compatible providers with enforced budget triplet, framework-neutral service and chat-history adapters in `agent_memory.integrations`.

### Changed
- Embeddings are optional: `MemoryEngine` no longer defaults to a fake embedder (`None` = lexical search); a failing
  embedder degrades to lexical search. `MemoryEngine(llm_provider=...)` accepts any `LLMProvider`.

### Fixed
- Deletion propagation was only exercised against test stubs; the real stores now implement the methods it calls.
- `verify_integrity` silently stopped after 10,000 events; it now checks the whole conversation and ordinal contiguity.
- `get_fact_as_of` could return tombstoned facts.
- Engine crashed with `IntegrityError` when a tentative proposal contradicted a confirmed fact (REVIEW path) or a
  candidate claim was re-asserted; revisions are now allocated collision-free.
