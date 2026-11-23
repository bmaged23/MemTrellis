"""Fact reconciliation engine preventing silent overwrites and managing fact versioning."""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Fact
from agent_memory.stm.fact_extractor import FactCandidate


class FactReconciliationOp(str, Enum):
    ADD = "ADD"
    LINK = "LINK"
    UPDATE = "UPDATE"
    SUPERSEDE = "SUPERSEDE"
    MERGE = "MERGE"
    SKIP = "SKIP"
    REVIEW = "REVIEW"
    RETRACT = "RETRACT"


@dataclass(frozen=True)
class FactReconciliationResult:
    operation: FactReconciliationOp
    fact: Fact
    affected_dependent_ids: List[str]
    rationale: str


class FactReconciler:
    """Reconciles incoming candidate claims against existing canonical fact state."""

    def reconcile_candidate(
        self,
        candidate: FactCandidate,
        existing_facts: List[Fact],
        tenant_id: str,
        user_id: str,
        observed_at: str,
        project_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        dependent_fact_ids: Optional[List[str]] = None,
    ) -> FactReconciliationResult:
        """
        Evaluates candidate against existing scoped facts to determine reconciliation action:
        Enforces no-silent-overwrite policy and explicit vs tentative authority.
        """
        # Find existing facts matching exact normalized entity_id and attribute
        exact_matches = [
            f
            for f in existing_facts
            if f.tenant_id == tenant_id
            and f.entity_id == candidate.entity_id
            and f.attribute == candidate.attribute
            and f.lifecycle in ("active_transient", "active_durable")
        ]

        # Case 1: No existing active claim -> ADD novel fact
        if not exact_matches:
            new_fact = Fact(
                fact_id=f"fact_{candidate.entity_id}_{candidate.attribute}_v1",
                tenant_id=tenant_id,
                user_id=user_id,
                project_id=project_id,
                conversation_id=conversation_id,
                entity_id=candidate.entity_id,
                attribute=candidate.attribute,
                value_json=candidate.value_json,
                claim_type=candidate.claim_type,
                assertion_status=candidate.assertion_status,
                lifecycle="active_durable" if candidate.assertion_status == "confirmed" else "candidate",
                observed_at=observed_at,
                revision=1,
                source_event_ids=candidate.source_event_ids,
            )
            return FactReconciliationResult(
                operation=FactReconciliationOp.ADD,
                fact=new_fact,
                affected_dependent_ids=[],
                rationale="Novel scoped claim added as revision 1",
            )

        current = exact_matches[0]

        # Case 2: Exact duplicate value and status -> SKIP
        if current.value_json == candidate.value_json:
            return FactReconciliationResult(
                operation=FactReconciliationOp.SKIP,
                fact=current,
                affected_dependent_ids=[],
                rationale="Exact duplicate claim already active; no state change",
            )

        # Case 3: Tentative or inferred proposal vs confirmed active fact -> REVIEW
        # A tentative proposal MUST NOT overwrite a confirmed decision!
        if candidate.assertion_status != "confirmed" and current.assertion_status == "confirmed":
            review_fact = Fact(
                fact_id=f"fact_{candidate.entity_id}_{candidate.attribute}_cand",
                tenant_id=tenant_id,
                user_id=user_id,
                project_id=project_id,
                conversation_id=conversation_id,
                entity_id=candidate.entity_id,
                attribute=candidate.attribute,
                value_json=candidate.value_json,
                claim_type=candidate.claim_type,
                assertion_status="tentative",
                lifecycle="needs_review",
                observed_at=observed_at,
                revision=current.revision,
                source_event_ids=candidate.source_event_ids,
            )
            return FactReconciliationResult(
                operation=FactReconciliationOp.REVIEW,
                fact=review_fact,
                affected_dependent_ids=[],
                rationale="Tentative proposal contradicts confirmed active decision; flagged for review",
            )

        # Case 4: Explicit confirmed update -> SUPERSEDE
        # Increment revision, mark previous superseded, flag dependents
        new_rev = current.revision + 1
        superseding_fact = Fact(
            fact_id=f"fact_{candidate.entity_id}_{candidate.attribute}_v{new_rev}",
            tenant_id=tenant_id,
            user_id=user_id,
            project_id=project_id,
            conversation_id=conversation_id,
            entity_id=candidate.entity_id,
            attribute=candidate.attribute,
            value_json=candidate.value_json,
            claim_type=candidate.claim_type,
            assertion_status="confirmed",
            lifecycle="active_durable",
            observed_at=observed_at,
            revision=new_rev,
            supersedes_id=current.fact_id,
            source_event_ids=candidate.source_event_ids,
        )
        affected = dependent_fact_ids or []
        return FactReconciliationResult(
            operation=FactReconciliationOp.SUPERSEDE,
            fact=superseding_fact,
            affected_dependent_ids=affected,
            rationale=f"Explicit confirmed replacement; supersedes {current.fact_id} to revision {new_rev}",
        )
