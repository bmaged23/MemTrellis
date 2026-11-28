# M17 Acceptance Report — Optional Extensions

> **Update 2026-11-28:** this report describes 2026-11-27. Current state: [project-status.md](../../project-status.md).

| Field | Value |
|-------|-------|
| **Status** | ⚠️ PARTIAL — compatibility adapters delivered; evidence-gated research items intentionally NOT built |
| **Commit** | uncommitted working tree (base `dcdac15`) |
| **Date** | 2026-11-27 |
| **Tests** | 8 new in `tests/integrations/test_openai_and_service_adapters.py`; 85 passing overall |

## Delivered (`src/agent_memory/integrations/`, stdlib only, not imported by the core)
- `openai_compat.py`: `OpenAICompatibleLLM` / `OpenAICompatibleEmbeddings` satisfying the `LLMProvider` / `EmbeddingProvider` protocols.
  Disabled unless `enabled=True` or `MEMTRELLIS_CLOUD_ENABLED=true`; **budget triplet** (`max_requests`, `max_tokens`, `max_estimated_spend_usd`)
  halts *before* the request that would cross a limit (tested per limit, and that nothing is sent afterwards). Injectable transport; tests use no network.
- `service.py`: `MemoryService` (dict-in/dict-out handlers for FastAPI-style wrapping) and `ChatMessageHistory` (duck-typed history).
  Tenant isolation verified, including that a wrong-tenant delete removes nothing and reports `deleted: False`.

## Not delivered, deliberately
M17's acceptance requires an *ablation showing measurable benefit*. No benchmark data exists (see M16), so building multimodal indexing,
learned routing, alternate graph stores or policy tuning would be unjustified. Not started.

## Honest limits
- No live-server test of the OpenAI-compatible adapter; spend estimation uses a caller-supplied price and is only as good as it.
- No LangChain / LangGraph / FastAPI adapter was tested against those libraries (none installed); the adapters are framework-neutral shapes only.
- No compatibility matrix or secure-migration write-up beyond `docs/guides/migration.md`.
