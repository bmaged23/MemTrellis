# MemTrellis Canonical Vocabulary & Concepts

> **Version**: 1.0 Normative Freeze  
> **Milestone**: M00 Architectural Freeze  
> **Status**: Accepted (ADR-0001)

---

This document establishes the official terminology for MemTrellis. All code, schemas, documentation, and error messages must adhere to these definitions.

---

### Core Terms

- **Event (`Event`)**: An immutable, atomic record of an interaction, message, tool call, or environment notification. Stored in the append-only event ledger with a monotonic ordinal, timestamp, cryptographic checksum, and role (`user`, `assistant`, `tool`, `system`).
- **Source (`Source`)**: An authoritative pointer to one or more event IDs (`source_event_ids`) that justify and ground a retained memory.
- **Fact (`Fact`)**: A structured Entity-Attribute-Value (EAV) assertion representing a discrete state, constraint, preference, or decision. Contains validity intervals (`valid_from`, `valid_to`), observation time (`observed_at`), revision number, and status (`candidate`, `active_transient`, `active_durable`, `needs_review`, `superseded`, `expired`, `deleted`).
- **Relationship (`Relationship`)**: A typed, directional link connecting two entities, facts, or episodes. Types include `depends_on`, `part_of`, `supports`, `contradicts`, `supersedes`, `references_episode`, and `derived_from`.
- **Episode (`Episode`)**: A coherent, bounded sequence of turns representing a single topic, discussion, or task phase. Defined by starting and ending event ordinals.
- **Chunk (`Chunk`)**: A contiguous slice of source events within an episode, partitioned for embedding, token budgeting, and indexing.
- **Summary (`Summary`)**: A faithful, compressed synthesis of an episode or chunk capturing core decisions, rationale, and unresolved items, anchored to source spans.
- **Memory Scope (`MemoryScope`)**: The boundary governing visibility and lifecycle. Dimensions include `tenant_id`, `organization_id`, `project_id`, `user_id`, `conversation_id`, and `agent_id`.
- **Snapshot (`Snapshot`)**: A point-in-time, read-consistent view of active facts and session state as of a specific event ordinal or timestamp ("as-of" query).
- **Query (`Query`)**: A retrieval request containing query text, scope filters, target memory types (facts, episodes, or both), and a token budget.
- **Trace (`Trace`)**: An auditable structured log recording the exact rationale, scores, evaluated branches, and latency of routing, extraction, consolidation, and retrieval decisions.
- **Version (`Version`)**: A monotonically increasing integer tracking mutations to an entity or fact. Updates produce a new version linking to the predecessor via `supersedes_id`.
- **Compaction (`Compaction`)**: The deterministic process of evicting or summarizing older turns from active prompt context to prevent token overflow while preserving canonical event evidence in durable storage.
- **Outbox (`Outbox`)**: A transactional table (`index_outbox`) where asynchronous tasks (embedding generation, full-text index updates) are enqueued atomically with database commits.
