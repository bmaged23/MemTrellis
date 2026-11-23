# MemTrellis Capability Levels & Operational Profiles

> **Version**: 1.0 Normative Freeze  
> **Milestone**: M00 Architectural Freeze  
> **Status**: Accepted (ADR-0001)

---

## 1. Five Capability Levels (L1 – L5)

Capability levels in MemTrellis are progressive convenience presets. They allow developers to start with a lightweight, dependency-free memory layer and scale up to adaptive, multi-agent long-term memory without rewriting application code.

```
       [L5: Adaptive]
             ▲  - Multi-stage retrieval & depth escalation (D1 -> D2 -> D3)
             │  - Dynamic token budgeting & counterfactual routing traces
       [L4: Relational]
             ▲  - Typed entity relationships (`depends_on`, `supports`, etc.)
             │  - Temporal "as-of" validity & cross-conversation scopes
       [L3: Semantic]
             ▲  - Structured fact extraction & reconciliation
             │  - Metadata-filtered hybrid search (BM25 + vectors)
       [L2: Episodic]
             ▲  - Chunk-first episode segmentation & narrative summaries
             │  - Historical episode search & open/paused topic tracking
       [L1: Core STM]
                - Exact recent turn window & token accounting
                - Deterministic compaction & persistent session checkpoints
                - Zero LLM / Zero embedding dependencies (Pure SQLite)
```

### Detailed Level Specifications

| Level | Name | Primary Features | Infrastructure Requirements | LLM / Embedding Needs |
| :--- | :--- | :--- | :--- | :--- |
| **L1** | **Core STM** | Exact recent turns, token accounting, deterministic window trimming, active session checkpoints. | SQLite (file or `:memory:`) | **None** (Provider-free baseline) |
| **L2** | **Episodic** | L1 + chunk-first topic segmentation, episode summarization, open/paused topic tracking, episode search. | SQLite | Local or mock summarizer; optional local embeddings |
| **L3** | **Semantic** | L2 + structured fact extraction, atomic EAV schema, fact reconciliation (`ADD`, `SUPERSEDE`, `MERGE`), hybrid retrieval. | Relational DB (SQLite / PostgreSQL) | Structured extraction model; dense embedding model |
| **L4** | **Relational** | L3 + versioned relationships, dependency impact analysis, temporal "as-of" queries, cross-conversation LTM promotion. | PostgreSQL + pgvector recommended | Extraction model with relation parsing; embedding provider |
| **L5** | **Adaptive** | L4 + dynamic context budgeting, four-router optimization, multi-depth escalation (D1/D2/D3), trace auditing. | PostgreSQL + pgvector + Observability | Router classifiers/models; full metric evaluation |

---

## 2. Invariant: Presets vs. Granular Feature Flags

Capability levels are **presets**, not rigid silos:
- A developer may select Level 3 (`Semantic`) but disable automatic episode summarization (`episode.enabled = false`).
- A developer may configure Level 1 (`Core STM`) but enable SQLite full-text search.
- **Mandatory Invariant**: Security isolation, source provenance, atomic transactions, deletion propagation, and crash recovery can **never** be disabled by any level or configuration flag.

---

## 3. Operational Profiles

Profiles provide pre-tuned configurations for common agent archetypes:

```yaml
# Example Profile Configurations
```

### 3.1 `chat-lite` (Lightweight Conversational Bot)
- **Target Level**: L1 + optional session summaries
- **Focus**: Ultra-low latency, zero external cloud costs.
- **Behavior**: Maintains a sliding window of recent turns, trims deterministically at 4,000 tokens, commits session checkpoint on close.

### 3.2 `conversation` (Standard Assistant)
- **Target Level**: L2
- **Focus**: Preserving conversational context over multi-turn dialogues.
- **Behavior**: Segments discussions into 2,000-token chunks, summarizes closed topics, recalls recent episode summaries.

### 3.3 `fact-centric` (Task & Configuration Agent)
- **Target Level**: L3 (with `episode.enabled: false`)
- **Focus**: Exact tracking of requirements, user settings, and constraints.
- **Behavior**: Bypasses narrative episode summaries; extracts atomic facts and immediately reconciles changes with read-your-writes guarantees.

### 3.4 `coding-agent` (Software Engineering Assistant)
- **Target Level**: L4
- **Focus**: Exact artifact recovery, technical decisions, dependency tracking.
- **Behavior**: Preserves exact code blocks; maintains `depends_on` relations between components; prioritizes D3 original event fallback over lossy summaries.

### 3.5 `research` (Deep Investigation & Literature Agent)
- **Target Level**: L4
- **Focus**: Source citations, temporal timeline, hypothesis tracking.
- **Behavior**: Source-first historical retrieval; tracks observation time vs. valid time; provides full citation links back to event IDs.

### 3.6 `team-multi-agent` (Multi-Agent Swarm / Pipeline)
- **Target Level**: L4/L5
- **Focus**: Cross-agent communication without state collision.
- **Behavior**: Enforces agent-private vs. shared project scopes; uses optimistic concurrency to resolve simultaneous fact updates.

### 3.7 `adaptive-full` (Enterprise Production System)
- **Target Level**: L5
- **Focus**: Optimal cost/quality trade-off across varying query complexities.
- **Behavior**: Dynamically routes queries to D1 (fast cache), D2 (hybrid search), or D3 (raw events); enforces strict token and latency budgets.

---

## 4. Configuration Dependency Validation

The configuration loader enforces dependency rules. If an invalid combination is detected, it fails fast with an actionable error:

```
[Level 3 Selected] ──requires──> [Fact Extractor Configured OR Explicit Facts Supplied]
[Level 2 Selected] ──requires──> [Summarizer Configured OR Explicit Summaries Supplied]
[pgvector driver]  ──requires──> [PostgreSQL storage driver]
[LTM Promotion]    ──requires──> [Canonical Store with multi-session support]
```
