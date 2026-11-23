"""Long-Term Memory (LTM) promotion decision router and retention policy engine."""

from enum import Enum
from typing import List, Optional, Tuple

from agent_memory.core.models import Episode, Fact


class LTMPromotionDecision(str, Enum):
    PROMOTE_DURABLE = "PROMOTE_DURABLE"
    KEEP_TRANSIENT = "KEEP_TRANSIENT"
    EXPIRE = "EXPIRE"
    REJECT = "REJECT"


class LTMPromotionRouter:
    """Evaluates candidate facts and finalized episodes for long-term durable promotion."""

    def __init__(self, policy: str = "evidence_based") -> None:
        self.policy = policy

    def evaluate_fact(self, fact: Fact, current_time_iso: Optional[str] = None) -> Tuple[LTMPromotionDecision, str]:
        """Evaluates whether a fact should enter durable cross-conversation storage."""
        # 1. Reject if no grounding source events exist
        if not fact.source_event_ids:
            return LTMPromotionDecision.REJECT, "Fact lacks source event provenance"

        # 2. Expire if valid_to is in the past
        if fact.valid_to and current_time_iso and fact.valid_to <= current_time_iso:
            return LTMPromotionDecision.EXPIRE, f"Fact validity expired at {fact.valid_to}"

        # 3. Explicit decision or constraint -> PROMOTE_DURABLE
        if fact.claim_type in ("explicit_decision", "constraint") and fact.assertion_status == "confirmed":
            return (
                LTMPromotionDecision.PROMOTE_DURABLE,
                f"Confirmed {fact.claim_type} has durable cross-session persistence value",
            )

        # 4. Tentative plan or observation -> KEEP_TRANSIENT
        if fact.assertion_status == "tentative" or fact.claim_type in ("tentative_plan", "observation"):
            return (
                LTMPromotionDecision.KEEP_TRANSIENT,
                "Tentative plan or transient observation kept in session scope only",
            )

        # 5. Policy check for preferences
        if fact.claim_type == "preference":
            if self.policy in ("evidence_based", "eager"):
                return LTMPromotionDecision.PROMOTE_DURABLE, "User preference promoted to durable memory"
            return LTMPromotionDecision.KEEP_TRANSIENT, "Preference kept transient under strict policy"

        return LTMPromotionDecision.KEEP_TRANSIENT, "Default transient retention"

    def evaluate_episode(self, episode: Episode) -> Tuple[LTMPromotionDecision, str]:
        """Evaluates whether an episode summary should be indexed in durable historical memory."""
        if not episode.source_spans:
            return LTMPromotionDecision.REJECT, "Episode has no source spans"

        if episode.status in ("closed", "revisited"):
            return (
                LTMPromotionDecision.PROMOTE_DURABLE,
                f"Finalized episode '{episode.topic}' promoted to historical memory",
            )

        return (
            LTMPromotionDecision.KEEP_TRANSIENT,
            "Episode is still open or paused in active STM buffer",
        )
