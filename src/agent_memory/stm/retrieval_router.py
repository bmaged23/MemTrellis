"""STM retrieval decision router evaluating facts and summary branches."""

from enum import Enum
from typing import Optional, Tuple


class STMRetrievalBranch(str, Enum):
    NEITHER = "NEITHER"
    FACTS_ONLY = "FACTS_ONLY"
    SUMMARIES_ONLY = "SUMMARIES_ONLY"
    BOTH = "BOTH"


class STMRetrievalRouter:
    """Evaluates query intent to route across facts, summaries, and evidence fallback."""

    def route_query(self, query: str) -> Tuple[STMRetrievalBranch, str, str]:
        """
        Determines the retrieval branch, depth ('D1', 'D2', 'D3'), and rationale.
        """
        q = query.strip().lower()

        # 1. Unrelated general questions / greetings -> NEITHER (D1)
        general_markers = ["hello", "hi", "how are you", "who are you", "what is 2+2", "write a poem"]
        if any(q.startswith(m) or q == m for m in general_markers):
            return (
                STMRetrievalBranch.NEITHER,
                "D1",
                "General chitchat or query requiring no stored memory",
            )

        # 2. Exact quote or verbatim detail -> BOTH or FACTS + Depth D3
        exact_markers = ["what exactly did i say", "exact quote", "exact code", "verbatim", "exact error"]
        if any(m in q for m in exact_markers):
            return (
                STMRetrievalBranch.FACTS_ONLY,
                "D3",
                "Query demands exact historical quote/code; triggering Depth D3 original event fallback",
            )

        # 3. Decision rationale -> BOTH (D2)
        rationale_markers = ["why did we", "reason for", "how did we decide", "what was the rationale"]
        if any(m in q for m in rationale_markers):
            return (
                STMRetrievalBranch.BOTH,
                "D2",
                "Decision rationale requires both current fact state and historical discussion episode",
            )

        # 4. Timeline or recap -> SUMMARIES_ONLY (D2)
        recap_markers = ["recap", "summarize", "timeline", "what did we do", "what happened"]
        if any(m in q for m in recap_markers):
            return (
                STMRetrievalBranch.SUMMARIES_ONLY,
                "D2",
                "Historical progression requires chronological episode summaries",
            )

        # 5. Current setting / active constraint -> FACTS_ONLY (D1)
        setting_markers = ["what is the current", "which database", "what setting", "active constraint", "configuration"]
        if any(m in q for m in setting_markers):
            return (
                STMRetrievalBranch.FACTS_ONLY,
                "D1",
                "Current state query satisfied directly by scoped active facts",
            )

        # 6. Default: BOTH (D2) for continuation or ambiguous queries
        return (
            STMRetrievalBranch.BOTH,
            "D2",
            "Broad task query; retrieving both active facts and recent episodic context",
        )
