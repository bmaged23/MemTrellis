"""High-level public MemoryEngine API implementing Level 1 Core capabilities."""

import uuid
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.budget import ContextManifest, TokenBudgetConfig
from agent_memory.core.models import Event, MemoryScope
from agent_memory.core.protocols import Clock, TokenCounter
from agent_memory.storage.sqlite_store import SQLiteEventStore
from agent_memory.stm.context import STMContextBuilder
from agent_memory.testing.fakes import FakeClock, FakeTokenCounter


class MemoryEngine:
    """Primary entry point for agent memory lifecycle and context management."""

    def __init__(
        self,
        db_path: str = ":memory:",
        level: int = 1,
        budget_config: Optional[TokenBudgetConfig] = None,
        clock: Optional[Clock] = None,
        token_counter: Optional[TokenCounter] = None,
    ) -> None:
        self.level = level
        self.clock = clock or FakeClock()
        self.token_counter = token_counter or FakeTokenCounter()
        self.budget_config = budget_config or TokenBudgetConfig()
        self.store = SQLiteEventStore(db_path=db_path)
        self.context_builder = STMContextBuilder(
            token_counter=self.token_counter,
            budget_config=self.budget_config,
        )
        self._checkpoints: Dict[Tuple[str, str], int] = {}

    def ingest(
        self,
        tenant_id: str,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        project_id: Optional[str] = None,
        task_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Event:
        """Ingests a conversational turn or tool interaction into the canonical ledger."""
        now_str = self.clock.now_utc().isoformat()
        uid = uuid.uuid4().hex[:10]
        event_id = f"evt_{conversation_id}_{uid}" if not idempotency_key else f"evt_{conversation_id}_{idempotency_key}"
        temp_event = Event(
            event_id=event_id,
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            project_id=project_id,
            task_id=task_id,
            ordinal=-1,  # auto-computed
            role=role,
            content=content,
            idempotency_key=idempotency_key,
            created_at=now_str,
            metadata=metadata or {},
        )
        return self.store.append_event(temp_event)

    def build_context(
        self,
        tenant_id: str,
        conversation_id: str,
        system_instruction: Optional[str] = None,
        tool_definitions: Optional[str] = None,
        active_state_text: Optional[str] = None,
        no_history: bool = False,
        use_checkpoint: bool = False,
    ) -> Tuple[List[Dict[str, str]], ContextManifest]:
        """Retrieves and compiles a token-bounded context window for LLM generation."""
        events = self.store.replay_events(tenant_id=tenant_id, conversation_id=conversation_id)
        checkpoint_ord = (
            self._checkpoints.get((tenant_id, conversation_id))
            if use_checkpoint
            else None
        )
        return self.context_builder.build_context(
            events=events,
            system_instruction=system_instruction,
            tool_definitions=tool_definitions,
            active_state_text=active_state_text,
            no_history=no_history,
            checkpoint_ordinal=checkpoint_ord,
        )

    def set_checkpoint(self, tenant_id: str, conversation_id: str, ordinal: int) -> None:
        """Sets an active session checkpoint ordinal."""
        self._checkpoints[(tenant_id, conversation_id)] = ordinal

    def close(self) -> None:
        """Closes underlying database connections."""
        self.store.close()
