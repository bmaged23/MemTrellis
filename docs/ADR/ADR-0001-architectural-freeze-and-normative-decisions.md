# ADR-0001: Architectural Freeze and v1.0 Normative Decisions

- **Status**: ACCEPTED
- **Date**: 2026-11-23
- **Author**: MemTrellis Maintainers
- **Milestone**: M00 (Product Charter and Architectural Freeze)

---

## 1. Context

The AI Memory Framework specification combines historical design documents (v0.1 architecture, v0.2 execution addendum, v0.3 Ollama cloud addendum) with normative v1.0 decisions. Prior to writing package code, an authoritative architectural freeze is required to resolve ambiguities, establish naming, define binding contracts, and set non-negotiable operational invariants.

---

## 2. Decisions & Normative Invariants

We formally adopt the following eight normative decisions (**N-01 through N-08**):

### Decision N-01: Provider-Neutral Protocol Interfaces
- The core framework shall have **no hard dependency** on any specific LLM provider, vector database, or hosting vendor.
- All LLM interactions, embeddings, and token counting are defined via abstract Python Protocols (`LLMProvider`, `EmbeddingProvider`, `TokenCounter`).
- Ollama Cloud is supported solely as an optional, opt-in integration target for limited smoke tests; it is never required for development, tests, or CI.

### Decision N-02: Five Capability Levels as Configurable Presets
- The system defines five progressive capability levels (**L1 Core**, **L2 Episodic**, **L3 Semantic**, **L4 Relational**, **L5 Adaptive**).
- Levels act as convenience presets. Features can be enabled or disabled via granular configuration flags, validated by a strict configuration dependency validator.
- Mandatory features (authorization, provenance, deletion propagation, retry/recovery) can **never** be disabled.

### Decision N-03: Four Independent Routers (8 Decisions) & 3 Retrieval Depths
- The memory orchestrator includes four independent routers:
  1. STM Indexing Router (Facts / Episodes)
  2. STM Retrieval Router (Active Facts / Recent Spans)
  3. LTM Indexing Router (Fact Promotion / Episode Promotion)
  4. LTM Retrieval Router (Durable Facts / Historical Episodes)
- Retrieval executes across three escalation depths:
  - **D1 Fast**: Scoped key facts and bounded recent turns.
  - **D2 Expanded**: Hybrid dense vector + BM25 search with relationship graph expansion.
  - **D3 Evidence**: Direct fallback to immutable raw event messages when exact details are required.

### Decision N-04: Canonical Event Ground Truth vs. Derived State
- Source messages in the append-only event ledger (`events`) are immutable ground truth.
- Structured facts (`facts`) represent authoritative current state only after explicit reconciliation (`ADD`, `SUPERSEDE`, `MERGE`, etc.).
- Episode summaries (`episodes`) describe historical narrative spans. A change in a decision updates the active fact without rewriting historical episode summaries.

### Decision N-05: Rebuildable Projections via Idempotent Outbox
- Vector embeddings, full-text search indexes, and relational graph caches are rebuildable projections.
- All projection writes are enqueued to an idempotent transactional outbox (`index_outbox`) during canonical database transactions. Stale workers may not overwrite newer revisions.

### Decision N-06: Zero-Cloud CI & Strict Budget Triplet
- Continuous integration and automated tests must pass 100% offline without network access or cloud API keys.
- When live cloud inference is explicitly enabled (`OLLAMA_CLOUD_ENABLED=true`), it is governed by an enforceable budget triplet: `max_requests`, `max_tokens`, and `max_estimated_spend_usd`. Reaching any limit halts execution immediately.

### Decision N-07: Provider and Model Compatibility Verification
- The framework makes no universal claims of compatibility with arbitrary models.
- Compatibility requires adapter-specific contract tests and capability discovery (structured JSON support, context window caps, error classification).

### Decision N-08: Definition of Done & Milestone Governance
- No milestone may be claimed as complete based on code generation alone.
- Every milestone requires:
  1. Implementation in `src/agent_memory/`
  2. Deterministic unit and integration tests
  3. Failure injection / property tests
  4. Documentation and configuration examples
  5. Machine-readable acceptance report verifying all exit criteria.

---

## 3. Project Naming & Packaging

- **Working Project Name**: `MemTrellis`
- **Internal Python Package**: `agent_memory` (importable as `import agent_memory`)
- **Distribution Package Name**: `memtrellis` (`pip install memtrellis`)
- **License**: MIT License (SPDX: `MIT`)

---

## 4. Consequences & Impact

- **Positive**: Eliminates architectural drift; guarantees local-first, offline-first development; prevents accidental vendor lock-in or unexpected cloud billing.
- **Negative**: Requires writing mock providers, test cassettes, and explicit protocol interfaces before integrating live models.
