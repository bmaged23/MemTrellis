"""Fact indexing decision router decoupling extraction triggers from write decisions."""

from enum import Enum
from typing import List, Optional, Tuple

from agent_memory.core.models import Event
from agent_memory.core.phrases import RoutingPhrases, starts_with_phrase
from agent_memory.core.text import tokenize


class FactIndexingAction(str, Enum):
    NO_OP = "NO_OP"
    EXTRACT_AND_RECONCILE = "EXTRACT_AND_RECONCILE"
    FLUSH_CANDIDATES = "FLUSH_CANDIDATES"
    PRE_COMPACTION_REVIEW = "PRE_COMPACTION_REVIEW"


class FactIndexingRouter:
    """Decides whether and how to trigger fact extraction from incoming turns."""

    def __init__(self, token_threshold: int = 3000, phrases: Optional[RoutingPhrases] = None) -> None:
        self.phrases = phrases or RoutingPhrases()
        self.token_threshold = token_threshold

    def route_turn(
        self,
        event: Event,
        conversation_tokens: int = 0,
        is_task_complete: bool = False,
    ) -> Tuple[FactIndexingAction, str]:
        """Evaluates input signals to determine fact processing action."""
        # 1. Pre-compaction review if near token threshold
        if conversation_tokens >= self.token_threshold:
            return (
                FactIndexingAction.PRE_COMPACTION_REVIEW,
                f"Conversation tokens ({conversation_tokens}) reached threshold ({self.token_threshold})",
            )

        # 2. Task completion triggers candidate buffer flush
        if is_task_complete:
            return (
                FactIndexingAction.FLUSH_CANDIDATES,
                "Task completed; flushing candidate fact buffer",
            )

        content = (event.content or "").strip().lower()

        # 3. Detect trivial chitchat / greetings -> NO_OP
        chitchat = self.phrases.chitchat
        if content in chitchat or len(content.split()) <= 2 and any(starts_with_phrase(content, m) for m in chitchat):
            return FactIndexingAction.NO_OP, "Trivial greeting or chitchat turn"

        # 4. Explicit decision / constraint markers -> EXTRACT_AND_RECONCILE
        if any(marker in content for marker in self.phrases.decision):
            return (
                FactIndexingAction.EXTRACT_AND_RECONCILE,
                "Explicit decision or constraint marker detected in turn",
            )

        # 5. Default: extract and reconcile for user assertions
        if event.role == "user" and len(tokenize(content)) > 3:  # works for scripts without spaces
            return (
                FactIndexingAction.EXTRACT_AND_RECONCILE,
                "Substantive user turn evaluated for candidate facts",
            )

        return FactIndexingAction.NO_OP, "No fact extraction triggers identified"
