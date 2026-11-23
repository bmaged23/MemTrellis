"""Core domain models for MemTrellis."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import hashlib
import json


@dataclass(frozen=True)
class Event:
    """Immutable event stored in canonical append-only ledger."""
    event_id: str
    tenant_id: str
    user_id: str
    conversation_id: str
    ordinal: int
    role: str
    created_at: str
    content: Optional[str] = None
    content_ref: Optional[str] = None
    project_id: Optional[str] = None
    task_id: Optional[str] = None
    source_type: str = "conversation"
    idempotency_key: Optional[str] = None
    previous_checksum: Optional[str] = None
    checksum: Optional[str] = None
    visibility: str = "public"
    schema_version: int = 1
    metadata: Dict[str, Any] = field(default_factory=dict)

    def calculate_checksum(self) -> str:
        payload = (
            f"{self.tenant_id}:{self.conversation_id}:{self.ordinal}:"
            f"{self.role}:{self.content or ''}:{self.content_ref or ''}:"
            f"{self.previous_checksum or ''}:{self.schema_version}"
        )
        return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


@dataclass
class Fact:
    """Canonical atomic structured fact assertion."""
    fact_id: str
    tenant_id: str
    user_id: str
    entity_id: str
    attribute: str
    value_json: Any
    claim_type: str
    assertion_status: str
    lifecycle: str
    observed_at: str
    revision: int
    source_event_ids: List[str]
    project_id: Optional[str] = None
    conversation_id: Optional[str] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    supersedes_id: Optional[str] = None
    embedding_model: Optional[str] = None
    index_state: str = "pending"
    pii_class: Optional[str] = None


@dataclass
class Episode:
    """Narrative summary of a bounded sequence of conversation events."""
    episode_id: str
    tenant_id: str
    user_id: str
    conversation_id: str
    topic: str
    status: str
    source_spans: List[Dict[str, Any]]
    summary_text: str
    created_at: str
    project_id: Optional[str] = None
    claim_evidence: List[Dict[str, Any]] = field(default_factory=list)
    summary_revision: int = 1
    index_state: str = "pending"
    links: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class Relation:
    """Directional typed relationship between facts or entities."""
    relation_id: str
    tenant_id: str
    from_id: str
    to_id: str
    relation_type: str
    source_event_ids: List[str]
    created_at: str
    status: str = "active"


@dataclass
class IndexJob:
    """Task record in transactional outbox for derived projections."""
    job_id: str
    memory_id: str
    projection_name: str
    target_version: int
    committed_at: str
    state: str = "pending"
    attempts: int = 0
    last_error: Optional[str] = None


@dataclass(frozen=True)
class MemoryScope:
    """Hierarchical authorization and visibility boundary."""
    tenant_id: str
    user_id: str
    project_id: Optional[str] = None
    conversation_id: Optional[str] = None
    agent_id: Optional[str] = None
