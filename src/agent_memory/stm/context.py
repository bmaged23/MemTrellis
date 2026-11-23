"""Short-Term Memory (STM) context builder and deterministic trimming logic."""

from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.budget import ContextManifest, TokenBudgetConfig
from agent_memory.core.models import Event
from agent_memory.core.protocols import TokenCounter


class STMContextBuilder:
    """Builds bounded context for prompts with deterministic trimming and atomic turn guarantees."""

    def __init__(
        self,
        token_counter: TokenCounter,
        budget_config: Optional[TokenBudgetConfig] = None,
    ) -> None:
        self.token_counter = token_counter
        self.budget_config = budget_config or TokenBudgetConfig()

    def build_context(
        self,
        events: List[Event],
        system_instruction: Optional[str] = None,
        tool_definitions: Optional[str] = None,
        active_state_text: Optional[str] = None,
        no_history: bool = False,
        checkpoint_ordinal: Optional[int] = None,
        model: str = "mock",
    ) -> Tuple[List[Dict[str, str]], ContextManifest]:
        """Constructs bounded message list and an auditable manifest."""
        sys_tokens = (
            self.token_counter.count_text(system_instruction, model=model)
            if system_instruction
            else 0
        )
        tool_tokens = (
            self.token_counter.count_text(tool_definitions, model=model)
            if tool_definitions
            else 0
        )
        state_tokens = (
            self.token_counter.count_text(active_state_text, model=model)
            if active_state_text
            else 0
        )

        manifest = ContextManifest(
            total_budget=self.budget_config.max_context_tokens,
            used_tokens=sys_tokens + tool_tokens + state_tokens,
            system_tokens=sys_tokens,
            tool_tokens=tool_tokens,
            state_tokens=state_tokens,
            reserved_output_tokens=self.budget_config.reserved_output_tokens,
        )

        final_messages: List[Dict[str, str]] = []
        if system_instruction:
            final_messages.append({"role": "system", "content": system_instruction})

        if active_state_text:
            final_messages.append({"role": "system", "content": f"<active_state>\n{active_state_text}\n</active_state>"})

        if no_history or not events:
            return final_messages, manifest

        # Filter events if checkpoint ordinal is specified
        filtered_events = events
        if checkpoint_ordinal is not None:
            filtered_events = [e for e in events if e.ordinal >= checkpoint_ordinal]

        # Partition events into atomic units (preserving assistant tool_calls + tool outputs)
        atomic_blocks = self._group_into_atomic_blocks(filtered_events)

        available_history_budget = max(
            0,
            self.budget_config.max_context_tokens
            - (
                manifest.used_tokens
                + self.budget_config.reserved_output_tokens
            ),
        )

        # Select blocks starting from the most recent backward
        selected_blocks: List[List[Event]] = []
        accumulated_tokens = 0

        for block in reversed(atomic_blocks):
            block_messages = [
                {"role": e.role, "content": e.content or ""} for e in block
            ]
            block_tokens = self.token_counter.count_messages(block_messages, model=model)

            if accumulated_tokens + block_tokens <= available_history_budget:
                selected_blocks.append(block)
                accumulated_tokens += block_tokens
                manifest.included_event_ids.extend([e.event_id for e in block])
            else:
                for e in block:
                    manifest.omitted_event_ids.append(e.event_id)
                    manifest.omission_reasons[e.event_id] = "token_budget_overflow"

        # Restore chronological order
        selected_blocks.reverse()
        for block in selected_blocks:
            for e in block:
                final_messages.append({"role": e.role, "content": e.content or ""})

        manifest.history_tokens = accumulated_tokens
        manifest.used_tokens += accumulated_tokens
        return final_messages, manifest

    def _group_into_atomic_blocks(self, events: List[Event]) -> List[List[Event]]:
        """Groups events into atomic blocks so tool-call pairs and atomic turns are never split."""
        blocks: List[List[Event]] = []
        i = 0
        n = len(events)
        while i < n:
            curr = events[i]
            # If an assistant triggers a tool, include following tool response(s) in same atomic unit
            if curr.role == "assistant" and i + 1 < n and events[i + 1].role == "tool":
                unit = [curr]
                i += 1
                while i < n and events[i].role == "tool":
                    unit.append(events[i])
                    i += 1
                blocks.append(unit)
            else:
                blocks.append([curr])
                i += 1
        return blocks
