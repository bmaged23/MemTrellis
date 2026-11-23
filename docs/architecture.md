# MemTrellis System Architecture & Technical Specification

> **Version**: 1.0 Normative Freeze  
> **Milestone**: M00 Architectural Freeze  
> **Status**: Accepted (ADR-0001)

---

## 1. Architectural Overview

MemTrellis provides a modular, layered architecture that strictly separates **canonical evidence storage** from **derived searchable projections**, and **short-term conversational context** from **long-term durable knowledge**.

```
+-------------------------------------------------------------------------------+
|                             Application Layer                                 |
|           (Agents, Chatbots, Autonomous Systems, Orchestrators)              |
+---------------------------------------+---------------------------------------+
                                        | ingest(), retrieve(), build_context()
                                        v
+-------------------------------------------------------------------------------+
|                         Memory Orchestrator                                   |
|   - Identity, Tenant, User, Scope Resolution & Authorization Enforcement      |
|   - Policy Provider & Feature Flag Gating                                     |
|   - Context Budget Allocator & Manifest Generator                             |
+--------------------+------------------------------------+---------------------+
                     |                                    |
                     v                                    v
+------------------------------------+   +------------------------------------+
|     Short-Term Memory (STM)        |   |      Long-Term Memory (LTM)        |
|------------------------------------|   |------------------------------------|
| - Exact Recent Turns (Window)      |   | - Durable Cross-Session Facts      |
| - Active Task State Record         |   | - Finalized Historical Episodes    |
| - Open / Paused Episode Buffer     |   | - Temporal & Relational Expansion  |
| - Active Structured Facts Overlay  |   | - Promotion & Expiry Policies      |
|                                    |   |                                    |
| [STM Indexing Router]              |   | [LTM Indexing Router]              |
|   -> Facts Branch: candidate detect|   |   -> Fact Promotion: durable check |
|   -> Episode Branch: chunk trigger |   |   -> Episode Promotion: long-term  |
| [STM Retrieval Router]             |   | [LTM Retrieval Router]             |
|   -> Active Facts + Recent Chunks  |   |   -> Durable Facts + Hist. Episodes|
+--------------------+---------------+   +----------------+-------------------+
                     |                                    |
                     +------------------+-----------------+
                                        |
                                        v
+-------------------------------------------------------------------------------+
|                      Unified Context Builder                                  |
|   - Budget Partitioning: System | Tools | Active State | Facts | Episodes     |
|   - Three-Depth Retrieval Escalation (D1 Fast -> D2 Expanded -> D3 Evidence)  |
|   - Deduplication, Temporal Conflict Resolution, Read-Your-Writes Merge       |
|   - Context Manifest Output with Token Counts and Omission Rationale          |
+---------------------------------------+---------------------------------------+
                                        |
                                        v
+-------------------------------------------------------------------------------+
|                    Canonical Storage & Projection Engine                      |
|-------------------------------------------------------------------------------|
|  [Canonical Store] (Authoritative)     [Derived Projections] (Rebuildable)    |
|  - Append-Only Event Ledger (`events`) - Dense Vectors (`memory_embeddings`)  |
|  - Versioned Facts (`facts`, revs)     - BM25 Full-Text Index (Events/Spans)  |
|  - Episodes & Mappings (`episodes`)    - Relational Adjacency Graph           |
|  - Processing Offsets (`checkpoints`)  - Transactional Outbox (`index_outbox`)|
+-------------------------------------------------------------------------------+
```

---

## 2. Dual Subsystem Semantics: STM vs. LTM

| Property | Short-Term Memory (STM) | Long-Term Memory (LTM) |
| :--- | :--- | :--- |
| **Primary Goal** | Immediate conversation continuity, low latency, active context | Durable cross-session recall, historical grounding, knowledge evolution |
| **Data Scope** | Current conversation, active task, immediate turns | User, project, tenant, organization wide |
| **Write Trigger** | Every turn completion, token pressure boundary | Explicit decision milestones, session close, promotion policy evaluation |
| **Authority** | In-memory active overlay + uncommitted candidate buffer | Canonical versioned state in durable database |
| **Compaction** | Deterministic window trimming or subepisode summarization | Expiry, tombstoning, and policy-driven retention cleanup |
| **Consistency** | Strict Read-Your-Writes for user corrections | Monotonic revisions; eventual consistency for vector projections |

---

## 3. The Four Independent Routers (8 Logical Decisions)

MemTrellis introduces four distinct routers. Each router independently evaluates two branches: **Structured Facts** and **Episodic Summaries**. This yields eight logical routing decisions without requiring eight separate LLM calls (deterministic rule guards execute first; classifiers evaluate ambiguity).

```
                      +-----------------------------+
                      |       Input Event / Turn    |
                      +--------------+--------------+
                                     |
              +----------------------+----------------------+
              |                                             |
              v                                             v
    [STM Indexing Router]                         [LTM Indexing Router]
    * Facts: Candidate detected?                  * Facts: Promote to durable?
    * Episodes: Boundary or threshold?            * Episodes: Promote to archive?
              |                                             |
              +----------------------+----------------------+
                                     |
                                     v
                      +-----------------------------+
                      |         Query / Intent      |
                      +--------------+--------------+
                                     |
              +----------------------+----------------------+
              |                                             |
              v                                             v
    [STM Retrieval Router]                        [LTM Retrieval Router]
    * Facts: Active state needed?                 * Facts: Cross-session facts?
    * Episodes: Recent context needed?            * Episodes: Historical recap?
```

### 3.1 Indexing Router Logic Matrix

| Input Signal | Facts Route Decision | Episode Route Decision |
| :--- | :--- | :--- |
| **Greeting / Chit-Chat** | `NO_OP` (no extraction) | `NO_OP` (do not index) |
| **Explicit Decision / Constraint** | Extract candidate, reconcile immediately, evaluate LTM | Only if topic milestone is reached |
| **Topic Completion / Task Done** | Flush pending candidate buffer | Finalize open episode, commit summary & chunks |
| **Brief Digression (1-2 turns)** | Review candidates | `PAUSE` active episode; do not force-close |
| **Token Threshold Exceeded** | Pre-compaction candidate review | Segment coherent turns into subepisode |
| **Duplicate Content** | Consolidator `SKIP` or attach evidence | Dedup source span before indexing |

### 3.2 Retrieval Router Logic Matrix

| Query Intent | Structured Facts Route | Historical Episodes Route | Fallback Route |
| :--- | :--- | :--- | :--- |
| **"What is current setting?"** | Recall exact active scoped facts | Omit | None |
| **"Why did we choose X?"** | Recall fact + version metadata | Retrieve decision episode | None |
| **"What exactly did I say?"** | Pointers only | Omit summary | **D3 Original Event Fallback** |
| **Continue Implementation** | Active constraints & unresolved tasks | Recent episode context | None |
| **Recap Timeline / History** | Temporal fact versions | Chronological episode summaries | None |
| **Unrelated Query** | Omit | Omit | None |

---

## 4. Three Retrieval Depths & Escalation

Retrieved context is retrieved progressively across three defined depths:
1. **D1 Fast (Scoped Key Facts)**: Direct key/attribute lookup and bounded recent turns from STM cache. Zero embedding calls.
2. **D2 Expanded (Hybrid Search & Reranking)**: Hybrid dense vector + BM25 lexical search over facts and episode summaries, followed by relationship graph expansion (`depends_on`, `supports`).
3. **D3 Evidence (Original Message Fallback)**: Direct retrieval of raw events from the immutable event ledger using exact full-text search, regex, or span IDs. Invoked when summaries omit exact code, numbers, or specific phrasing.

---

## 5. Storage Architecture & Data Schema

### 5.1 Storage Separation Principle
- **Canonical Store (Authoritative)**: Append-only event ledger and relational tables (`events`, `facts`, `fact_revisions`, `episodes`, `relations`). These tables are durable and acid-compliant.
- **Search Projections (Rebuildable)**: Vector tables (`memory_embeddings`), BM25 indexes, and adjacency caches. If corrupted, deleted, or if models change, projections are completely rebuilt from the canonical store.

### 5.2 Canonical Data Entities

#### Event (`events`)
```json
{
  "event_id": "evt_001",
  "tenant_id": "tenant_default",
  "user_id": "user_123",
  "conversation_id": "conv_abc",
  "project_id": "proj_memtrellis",
  "ordinal": 1,
  "role": "user",
  "content": "Let's use PostgreSQL with pgvector for the LTM backend.",
  "content_ref": null,
  "created_at": "2026-11-23T10:00:00Z",
  "checksum": "sha256-abcdef123456...",
  "visibility": "public"
}
```

#### Fact (`facts`)
```json
{
  "fact_id": "fact_102",
  "tenant_id": "tenant_default",
  "user_id": "user_123",
  "project_id": "proj_memtrellis",
  "conversation_id": "conv_abc",
  "entity_id": "ltm_backend",
  "attribute": "database",
  "value_json": "PostgreSQL + pgvector",
  "claim_type": "explicit_decision",
  "assertion_status": "confirmed",
  "lifecycle": "active_durable",
  "valid_from": "2026-11-23T10:00:00Z",
  "valid_to": null,
  "observed_at": "2026-11-23T10:00:05Z",
  "revision": 1,
  "supersedes_id": null,
  "source_event_ids": ["evt_001"],
  "pii_class": "none"
}
```

#### Episode (`episodes`)
```json
{
  "episode_id": "ep_042",
  "tenant_id": "tenant_default",
  "user_id": "user_123",
  "project_id": "proj_memtrellis",
  "conversation_id": "conv_abc",
  "topic": "Backend Database Selection",
  "status": "closed",
  "message_ranges": [{"start_ordinal": 1, "end_ordinal": 15}],
  "summary_text": "Selected PostgreSQL with pgvector for persistent LTM storage due to relational integrity and vector support.",
  "source_claim_links": ["fact_102"],
  "summary_revision": 1,
  "embedding_status": "indexed",
  "created_at": "2026-11-23T10:15:00Z"
}
```

#### Relation (`relations`)
```json
{
  "relation_id": "rel_005",
  "tenant_id": "tenant_default",
  "from_id": "fact_102",
  "to_id": "fact_089",
  "relation_type": "depends_on",
  "source_event_ids": ["evt_001"],
  "status": "active",
  "created_at": "2026-11-23T10:00:05Z"
}
```

#### IndexJob (`index_outbox`)
```json
{
  "job_id": "job_991",
  "memory_id": "fact_102",
  "projection_name": "vector_bge_m3",
  "target_version": 1,
  "state": "pending",
  "attempts": 0,
  "last_error": null,
  "committed_at": "2026-11-23T10:00:06Z"
}
```

---

## 6. Provider-Neutral Protocol Contracts

All model operations, vector calculations, and token counting are decoupled behind Python Protocols (`typing.Protocol`):

```python
class LLMProvider(Protocol):
    async def generate(self, request: GenerationRequest) -> GenerationResult: ...
    async def capabilities(self) -> ModelCapabilities: ...

class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str], *, purpose: str) -> EmbeddingBatch: ...
    async def metadata(self) -> EmbeddingMetadata: ...

class TokenCounter(Protocol):
    def count(self, messages: list[Message], *, model: str) -> int: ...

class CanonicalStore(Protocol):
    async def append_event(self, event: Event) -> int: ...
    async def commit_fact(self, fact: Fact) -> None: ...
    async def get_active_facts(self, scope: Scope) -> list[Fact]: ...

class SearchBackend(Protocol):
    async def search_vectors(self, query_vec: list[float], k: int, scope: Scope) -> list[SearchResult]: ...
    async def search_lexical(self, query_text: str, k: int, scope: Scope) -> list[SearchResult]: ...
```

---

## 7. Context Budget Allocation & Manifest

Context window construction allocates tokens dynamically within hard reserved limits:
1. **Reserved Slots**:
   - `System Instructions & Guardrails`: Fixed reservation (e.g. 1,000 tokens).
   - `Tool Call Definitions & Protocol`: Fixed reservation (e.g. 1,500 tokens).
   - `LLM Generation Reserve`: Guaranteed response headroom (e.g. 2,048 tokens).
2. **Dynamic Slots**:
   - `Exact Recent Turns`: Sliding window of most recent user/assistant turns.
   - `Active State & Protected Constraints`: Unresolved tasks and mandatory requirements.
   - `Retrieved Facts & Episodes`: Scored candidates from D1/D2 retrieval.
   - `Original Evidence`: Raw excerpts from D3 fallback.
3. **Context Manifest**: Every prompt compilation generates an auditable manifest containing exact token usage, included record IDs, and explicit reasons for omitted candidates.
