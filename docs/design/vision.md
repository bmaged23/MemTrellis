# MemTrellis Product Vision & Charter

> **Version**: 1.0  
> **Status**: Frozen / Normative (Milestone M00)  
> **License**: MIT (SPDX: MIT)  
> **Repository**: `MemTrellis`  
> **Internal Module**: `src/agent_memory/`

---

## 1. Executive Summary

**MemTrellis** is an extensible, provider-neutral, evidence-backed short-term (STM) and long-term (LTM) memory operating layer for AI agents.

### The Tagline
> *"Memory that knows what changed, where it came from, and when to retrieve it."*

In modern AI agent architectures, memory is frequently treated as an afterthought—either as an unbounded raw context window, a lossy rolling summary, or an unstructured vector database dump. These approaches fail in production:
- **Cost & Latency Explosion**: Unbounded prompts scale linearly or quadratically in cost and degrade LLM reasoning performance.
- **Catastrophic Forgetting & Drift**: Rolling summarizers silently omit critical identifiers, constraints, and chronological nuances.
- **Semantic Mismatch & False Overwrites**: Plain vector similarity cannot distinguish between an active decision, a tentative proposal, an explicit correction, or a retracted constraint.
- **Multi-Agent & Security Failures**: Multi-agent platforms leak sensitive scopes when permissions are evaluated solely via prompt instructions rather than below the LLM at the data layer.
- **Unverifiable Evaluation**: Traditional benchmarks report single blended numbers that hide pipeline failures across extraction, consolidation, routing, and retrieval.

MemTrellis solves these fundamental challenges by decoupling **canonical event evidence** from **derived search projections**, maintaining **structured facts** alongside **episodic narrative summaries**, and providing **four independent routing decisions** across STM and LTM.

---

## 2. Product Principles

1. **Evidence Before Inference**: Every retained fact, relationship, and episode summary is strictly grounded in immutable source messages, tool invocations, or explicit user events.
2. **Storage Is Not Prompt**: Persistent memory archives may grow indefinitely; injected prompt context must remain strictly bounded, audited, and query-dependent.
3. **Current State vs. Historical Narrative**: Structured facts represent current state and temporal validity; episode summaries capture historical narrative and rationale. A change in decision updates the active fact version without rewriting historical episode summaries.
4. **Canonical Data First, Indexes Second**: The append-only event ledger and versioned relational tables are authoritative ground truth. Vector embeddings, BM25 full-text indexes, and graph caches are disposable, rebuildable projections.
5. **Progressive Disclosure**: Level 1 (Core STM) runs out-of-the-box with zero external dependencies, zero LLM calls, and zero embedding models. Advanced capabilities (L2–L5) are incrementally activated without changing application code.
6. **No Silent Destructive Overwrites**: Fact modifications create explicit version chains (`supersedes_id`) and conflict states (`needs_review`). User-controlled deletions propagate deterministically across all projections.
7. **Metrics Over Marketing**: No capability or benchmark score is claimed without deterministic fixtures, baseline comparisons, cost/quality curves, and reproducible run artifacts.
8. **Privacy & Security by Design**: Tenant, user, and project scope enforcement occurs at the storage query boundary, never solely through prompt steering.

---

## 3. Target Audiences & Value Propositions

| Segment | Primary Need | MemTrellis Value Proposition |
| :--- | :--- | :--- |
| **Solo Builders & Hackers** | Zero-friction local setup without API costs or Docker complexity | **Level 1 Core STM**: Local SQLite, deterministic window trimming, persistent checkpoints with 0 LLM/embedding calls. |
| **Agent Developers** | Stateful task execution and project continuity across multi-day sessions | Structured facts, episodic summaries, temporal versioning, and exact evidence pointers. |
| **Research Teams** | Reproducible evaluations and transparent ablation analysis | Modular benchmark harness, synthetic case registries, separated pipeline metrics, and deterministic replay. |
| **Enterprise Integrators** | Strict data isolation, compliance, auditability, and right-to-delete | Hard tenant/user/project scoping, cryptographically validated event chains, deletion receipts, and PII redaction. |
| **Multi-Agent Platforms** | Coordinated state without race conditions or cross-agent leakage | Scoped private/shared memory stores, optimistic concurrency checks, and dependency impact analysis. |

---

## 4. Functional Boundaries & Scope

### In-Scope
- Single-turn and multi-turn conversational memory.
- Structured, temporal, and relational facts (Entity-Attribute-Value assertions with temporal intervals).
- Chunk-first topic-based episode segmentation and summarization.
- Short-term context budgeting, turn compaction, and session checkpoints.
- Long-term memory promotion, cross-session retrieval, and tombstoning.
- Three-depth adaptive retrieval: D1 Fast (scoped key facts), D2 Expanded (hybrid vector + BM25 + relation expansion), D3 Evidence (original message fallback).
- Idempotent transactional outbox for derived index synchronization.
- Deterministic test fixtures, failure injection, and standardized benchmark adapters (LongMemEval, MemoryAgentBench, MemoryCaseBench).
- Provider-agnostic interfaces for LLM inference, embeddings, and storage.

### Explicit Non-Goals
1. **No Autonomous "Truth" Oracle**: MemTrellis does not decide external real-world truth; it faithfully records and reconciles claims asserted by users and models with explicit provenance.
2. **Not a General Business Database Replacement**: It does not replace application primary databases (e.g. ERP, CRM, inventory catalogs).
3. **No Claim of Flawless Summary Detail**: Summaries are lossy by definition; exact details (code, identifiers, hashes) are recovered through D3 original event fallback.
4. **No Mandatory Cloud or SaaS Dependency**: Core functionality does not require hosted APIs, proprietary vector services, or cloud LLMs.
5. **No Out-of-the-Box Regulatory Legal Certification**: Provides audit trails, deletion propagation, and encryption interfaces, but compliance certification is the responsibility of the deployment operator.

---

## 5. Risk Register & Mitigations

| Risk | Description | Mitigation Strategy |
| :--- | :--- | :--- |
| **R-01: Hallucination & False Facts** | Model-assisted extractors generate incorrect or imaginary facts. | Strict Pydantic JSON validation, confidence categorization, source evidence anchoring, and non-destructive `needs_review` conflict states. |
| **R-02: Prompt Budget Explosion** | Retained memories exceed LLM context windows or inflate inference costs. | Hard token budgets partitioned into reserved slots (system, tools, active state, facts, summaries, output) with audited context manifests. |
| **R-03: Architectural Overengineering** | Complex L5 features burden simple applications. | Five progressive capability presets (L1–L5); L1 has zero LLM/embedding dependencies; feature-level dependency validator rejects invalid configurations. |
| **R-04: Irrecoverable Summary Loss** | Crucial numbers or quotes are omitted during episode summarization. | Dual indexing: original canonical events remain searchable via BM25/exact queries and are accessible via D3 evidence escalation. |
| **R-05: Stale State After Writes** | Asynchronous vector workers delay visibility of recent user corrections. | In-memory/relational active-state overlay with read-your-writes guarantees on every acknowledged turn. |
| **R-06: Cross-Tenant Data Leakage** | Memory from Tenant A leaks into Tenant B during vector search. | Tenant/user filters enforced as mandatory query predicates in the storage engine before vector or lexical ranking. |
| **R-07: Benchmark Contamination & Overfitting** | Training or prompt tuning leaks benchmark test answers. | Strict train/dev/test separation, immutable dataset manifests, zero-cloud CI default, and synthetic test suites (MemoryCaseBench). |
| **R-08: Cloud API Depletion** | Integration tests drain developer cloud credits or hit rate limits. | Zero-cloud CI default (`OLLAMA_CLOUD_ENABLED=false`), budget triplet enforcement (requests, tokens, USD caps), and byte-for-byte replay cassettes. |
