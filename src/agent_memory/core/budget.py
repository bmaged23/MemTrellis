"""Token budget definitions and context manifest structures."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class TokenBudgetConfig:
    """Configured partition limits for language model context window."""
    max_context_tokens: int = 8192
    reserved_system_tokens: int = 500
    reserved_tool_tokens: int = 500
    reserved_output_tokens: int = 1024
    reserved_state_tokens: int = 300

    @property
    def dynamic_history_budget(self) -> int:
        """Remaining tokens available for conversation history and memory retrieval."""
        reserved = (
            self.reserved_system_tokens
            + self.reserved_tool_tokens
            + self.reserved_output_tokens
            + self.reserved_state_tokens
        )
        return max(0, self.max_context_tokens - reserved)


@dataclass
class ContextManifest:
    """Auditable manifest detailing token distribution and inclusion/omission decisions."""
    total_budget: int
    used_tokens: int
    system_tokens: int = 0
    tool_tokens: int = 0
    state_tokens: int = 0
    history_tokens: int = 0
    memory_tokens: int = 0
    reserved_output_tokens: int = 0
    included_event_ids: List[str] = field(default_factory=list)
    omitted_event_ids: List[str] = field(default_factory=list)
    omission_reasons: Dict[str, str] = field(default_factory=dict)
    flagged_memory_ids: Dict[str, List[str]] = field(default_factory=dict)  # suspected prompt injection
