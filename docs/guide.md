# Guide: STM and LTM workflows

All snippets run offline with the bundled fakes (`agent_memory.testing.fakes`).

## 1. Write path
`MemoryEngine.ingest(tenant, user, conversation, role, content, idempotency_key=...)` appends to the hash-chained ledger.
Re-sending the same `idempotency_key` returns the original event (safe retries). `event_store.verify_integrity(...)`
detects any out-of-band edit.

## 2. Facts (L3)
Build `FactCandidate`s (your extractor, or `StructuredFactExtractor`) and call `engine.commit_fact_candidate`.
- `confirmed` + no existing claim -> `ADD` (active). Any other status stays a `candidate`.
- `confirmed` with a different value -> `SUPERSEDE` (old revision kept, queryable via `get_fact_as_of`).
- `tentative` against a confirmed fact -> `REVIEW` (held as `needs_review`; never overwrites).
- identical value -> `SKIP`.

## 3. Reading
`await engine.retrieve(tenant, query)` routes to facts and/or summaries and escalates D1 -> D2 -> D3 (raw events).
`await engine.build_context(...)` returns `(messages, manifest)`; the manifest lists what was included or omitted and why.

## 4. LTM and adaptive retrieval (L4/L5)
Promote facts with `LTMStore.promote_fact` (see `LTMPromotionRouter` for policy). `AdaptiveRetriever.retrieve_adaptive`
tries exact lookup first, then hybrid search, escalates for verbatim requests, and **abstains** when nothing is relevant.

## 5. Deletion
`DeletionPropagator.delete(id, tenant)` cascades through events, facts (whole supersession chain), LTM, outbox and the
index; `canary_query` verifies no residue. Deleted rows are tombstoned, so the hash chain stays valid.

## 6. Custom providers
Implement the Protocols in `agent_memory.core.protocols` and pass them in:
`MemoryEngine(llm_provider=..., embedding_provider=...)`. Both are optional.
Note: `commit_fact_candidate` takes facts you already built; running the LLM extractor automatically inside `ingest`
is not wired yet.

## 7. Adapting the routers to your users
The query, fact-indexing and evidence routers match trigger phrases; extend them without touching the code:
```python
from agent_memory.core.phrases import RoutingPhrases
phrases = RoutingPhrases().extend(recap=("catch me up",), decision=("we will go with",))
engine = MemoryEngine(phrases=phrases)
```
Pass the same object to `AdaptiveRetriever(phrases=...)`. `PromptInjectionGuard(extra_patterns=[(regex, category)])`
adds injection patterns; the built-in ones only catch the listed phrasings, so extend them for your users' wording.
The rule-based extraction fallback and pronoun rewriting are not configurable yet. Changing the embedding model
affects search ranking only, not any of these.

## 8. Embeddings are optional
- **No embedding provider (the default):** episode search uses lexical token overlap. No model, no network.
- **With a provider:** episode summaries and queries are embedded and ranked by cosine similarity.
- **If the provider fails** (outage, 429, timeout): indexing keeps the episode (lexically searchable) and queries
  fall back to lexical search instead of raising.
- Changing embedding models: use `EmbeddingMigrationEngine` (see `docs/migration.md`).

### Recommended embedding model
**Not yet validated.** Any model behind the `EmbeddingProvider` protocol works; vectors from different models are not
comparable, so pick one and keep it (or run a migration). A specific recommendation will be listed here once it has been
tested on MemoryCaseBench. Until then, treat lexical-only mode as the supported baseline.
