"""Fact indexing decision router decoupling extraction triggers from write decisions."""

from enum import Enum
from typing import List, Optional, Tuple

from agent_memory.core.models import Event


class FactIndexingAction(str, Enum):
    NO_OP = "NO_OP"
    EXTRACT_AND_RECONCILE = "EXTRACT_AND_RECONCILE"
    FLUSH_CANDIDATES = "FLUSH_CANDIDATES"
    PRE_COMPACTION_REVIEW = "PRE_COMPACTION_REVIEW"


class FactIndexingRouter:
    """Decides whether and how to trigger fact extraction from incoming turns."""

    def __init__(self, token_threshold: int = 3000) -> None:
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
        chitchat_markers = ["hello", "hi", "hey", "good morning", "good evening", "thanks", "thank you", "bye"]
        if content in chitchat_markers or len(content.split()) <= 2 and any(content.startswith(m) for m in chitchat_markers):
            return FactIndexingAction.NO_OP, "Trivial greeting or chitchat turn"

        # 4. Explicit decision / constraint markers -> EXTRACT_AND_RECONCILE
        decision_markers = [
            "use ", "decide", "switch to", "prefer", "require", "must ",
            "set ", "select", "change to", "always", "never", "constraint", "our database is"
        ]
        if any(marker in content for marker in decision_markers):
            return (
                FactIndexingAction.EXTRACT_AND_RECONCILE,
                "Explicit decision or constraint marker detected in turn",
            )

        # 5. Default: extract and reconcile for user assertions
        if event.role == "user" and len(content.split()) > 3:
            return (
                FactIndexingAction.EXTRACT_AND_RECONCILE,
                "Substantive user turn evaluated for candidate facts",
            )

        return FactIndexingAction.NO_OP, "No fact extraction triggers identified"
