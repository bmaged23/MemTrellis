"""Baseline evaluation runners B0 and B1 for Short-Term Memory."""

from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.budget import TokenBudgetConfig
from agent_memory.core.models import Event
from agent_memory.core.protocols import TokenCounter
from agent_memory.stm.context import STMContextBuilder


class BaselineB0RecentTurns:
    """Baseline B0: Fixed number of most recent raw turns with no compaction."""

    def __init__(self, max_turns: int = 5) -> None:
        self.max_turns = max_turns

    def run(self, events: List[Event]) -> List[Dict[str, str]]:
        recent = events[-self.max_turns :] if len(events) > self.max_turns else events
        return [{"role": e.role, "content": e.content or ""} for e in recent]


class BaselineB1SlidingWindow:
    """Baseline B1: Pure sliding token window under hard budget."""

    def __init__(self, token_counter: TokenCounter, max_tokens: int = 2000) -> None:
        self.context_builder = STMContextBuilder(
            token_counter=token_counter,
            budget_config=TokenBudgetConfig(
                max_context_tokens=max_tokens,
                reserved_system_tokens=0,
                reserved_tool_tokens=0,
                reserved_output_tokens=0,
                reserved_state_tokens=0,
            ),
        )

    def run(self, events: List[Event]) -> Tuple[List[Dict[str, str]], int]:
        messages, manifest = self.context_builder.build_context(events)
        return messages, manifest.used_tokens
