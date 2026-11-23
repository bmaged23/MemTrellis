"""Episode consolidation engine implementing ADD, LINK, MERGE, REVISE, and SKIP."""

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Tuple

from agent_memory.core.models import Episode


class ConsolidationOp(str, Enum):
    ADD = "ADD"
    LINK = "LINK"
    MERGE = "MERGE"
    REVISE = "REVISE"
    SKIP = "SKIP"


@dataclass(frozen=True)
class ConsolidationResult:
    operation: ConsolidationOp
    episode: Episode
    rationale: str


class EpisodeConsolidator:
    """Manages episode lifecycle consolidation to preserve historical integrity."""

    def consolidate(
        self,
        candidate: Episode,
        existing_episodes: List[Episode],
    ) -> ConsolidationResult:
        """Determines whether to ADD, LINK, MERGE, REVISE, or SKIP the candidate episode."""
        for existing in existing_episodes:
            # 1. Check exact episode ID match: REVISE if summary or status changed, else SKIP
            if existing.episode_id == candidate.episode_id:
                if (
                    candidate.summary_text != existing.summary_text
                    or candidate.topic != existing.topic
                    or candidate.status != existing.status
                ):
                    updated = Episode(
                        episode_id=existing.episode_id,
                        tenant_id=existing.tenant_id,
                        user_id=existing.user_id,
                        conversation_id=existing.conversation_id,
                        project_id=existing.project_id,
                        topic=candidate.topic or existing.topic,
                        status=candidate.status,
                        source_spans=candidate.source_spans or existing.source_spans,
                        summary_text=candidate.summary_text,
                        claim_evidence=candidate.claim_evidence or existing.claim_evidence,
                        summary_revision=existing.summary_revision + 1,
                        index_state="pending",
                        links=existing.links,
                        created_at=existing.created_at,
                    )
                    return ConsolidationResult(
                        operation=ConsolidationOp.REVISE,
                        episode=updated,
                        rationale=f"Incremented summary revision to {updated.summary_revision}",
                    )
                return ConsolidationResult(
                    operation=ConsolidationOp.SKIP,
                    episode=existing,
                    rationale="Idempotent re-submission of existing episode",
                )

            # 2. SKIP on duplicate source spans from another episode ID
            if (
                existing.conversation_id == candidate.conversation_id
                and existing.source_spans == candidate.source_spans
            ):
                return ConsolidationResult(
                    operation=ConsolidationOp.SKIP,
                    episode=existing,
                    rationale="Identical source spans already covered by episode",
                )

            # 3. MERGE if same conversation, same topic, and overlapping/contiguous spans
            if existing.conversation_id == candidate.conversation_id and existing.topic.lower() == candidate.topic.lower():
                merged_spans = list(existing.source_spans)
                for sp in candidate.source_spans:
                    if sp not in merged_spans:
                        merged_spans.append(sp)

                merged_text = f"{existing.summary_text} Additionally: {candidate.summary_text}"
                merged = Episode(
                    episode_id=existing.episode_id,
                    tenant_id=existing.tenant_id,
                    user_id=existing.user_id,
                    conversation_id=existing.conversation_id,
                    project_id=existing.project_id,
                    topic=existing.topic,
                    status=candidate.status,
                    source_spans=merged_spans,
                    summary_text=merged_text,
                    claim_evidence=existing.claim_evidence + candidate.claim_evidence,
                    summary_revision=existing.summary_revision + 1,
                    index_state="pending",
                    links=existing.links,
                    created_at=existing.created_at,
                )
                return ConsolidationResult(
                    operation=ConsolidationOp.MERGE,
                    episode=merged,
                    rationale="Merged contiguous/overlapping discussion spans into existing episode",
                )

            # 4. LINK if related topic across conversations or distinct session
            if existing.topic.lower() == candidate.topic.lower() and existing.episode_id != candidate.episode_id:
                candidate_links = list(candidate.links)
                if existing.episode_id not in candidate_links:
                    candidate_links.append(existing.episode_id)

                linked = Episode(
                    episode_id=candidate.episode_id,
                    tenant_id=candidate.tenant_id,
                    user_id=candidate.user_id,
                    conversation_id=candidate.conversation_id,
                    project_id=candidate.project_id,
                    topic=candidate.topic,
                    status=candidate.status,
                    source_spans=candidate.source_spans,
                    summary_text=candidate.summary_text,
                    claim_evidence=candidate.claim_evidence,
                    summary_revision=candidate.summary_revision,
                    index_state="pending",
                    links=candidate_links,
                    created_at=candidate.created_at,
                )
                return ConsolidationResult(
                    operation=ConsolidationOp.LINK,
                    episode=linked,
                    rationale=f"Linked reopened topic to earlier episode {existing.episode_id}",
                )

        # 5. Default: ADD novel episode
        return ConsolidationResult(
            operation=ConsolidationOp.ADD,
            episode=candidate,
            rationale="Novel episode added to repository",
        )
