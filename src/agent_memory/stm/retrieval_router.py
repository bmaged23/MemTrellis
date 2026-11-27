"""STM retrieval decision router evaluating facts and summary branches."""

from enum import Enum
from typing import Optional, Tuple

from agent_memory.core.phrases import RoutingPhrases, starts_with_phrase


class STMRetrievalBranch(str, Enum):
    NEITHER = "NEITHER"
    FACTS_ONLY = "FACTS_ONLY"
    SUMMARIES_ONLY = "SUMMARIES_ONLY"
    BOTH = "BOTH"


DEFAULT_RATIONALE = "Broad task query; retrieving both active facts and recent episodic context"


class STMRetrievalRouter:
    """Evaluates query intent to route across facts, summaries, and evidence fallback."""

    def __init__(self, phrases: Optional[RoutingPhrases] = None) -> None:
        self.phrases = phrases or RoutingPhrases()

    def route_query(self, query: str) -> Tuple[STMRetrievalBranch, str, str]:
        """
        Determines the retrieval branch, depth ('D1', 'D2', 'D3'), and rationale.
        """
        q = query.strip().lower()

        # 1. Unrelated general questions / greetings -> NEITHER (D1)
        if any(starts_with_phrase(q, m) for m in self.phrases.greetings):
            return (
                STMRetrievalBranch.NEITHER,
                "D1",
                "General chitchat or query requiring no stored memory",
            )

        # 2. Exact quote or verbatim detail -> BOTH or FACTS + Depth D3
        if any(m in q for m in self.phrases.exact):
            return (
                STMRetrievalBranch.FACTS_ONLY,
                "D3",
                "Query demands exact historical quote/code; triggering Depth D3 original event fallback",
            )

        # 3. Decision rationale -> BOTH (D2)
        if any(m in q for m in self.phrases.rationale):
            return (
                STMRetrievalBranch.BOTH,
                "D2",
                "Decision rationale requires both current fact state and historical discussion episode",
            )

        # 4. Timeline or recap -> SUMMARIES_ONLY (D2)
        if any(m in q for m in self.phrases.recap):
            return (
                STMRetrievalBranch.SUMMARIES_ONLY,
                "D2",
                "Historical progression requires chronological episode summaries",
            )

        # 5. Current setting / active constraint -> FACTS_ONLY (D1)
        if any(m in q for m in self.phrases.setting):
            return (
                STMRetrievalBranch.FACTS_ONLY,
                "D1",
                "Current state query satisfied directly by scoped active facts",
            )

        # 6. Default: BOTH (D2) for continuation or ambiguous queries
        return (
            STMRetrievalBranch.BOTH,
            "D2",
            DEFAULT_RATIONALE,
        )
