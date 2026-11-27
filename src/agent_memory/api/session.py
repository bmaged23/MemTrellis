"""A handle bound to one tenant (and optionally one project), for code that must not choose them."""

from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.budget import ContextManifest
from agent_memory.core.models import Episode, Event, Fact
from agent_memory.security.deletion_propagator import DeletionPropagator, DeletionReceipt
from agent_memory.stm.fact_extractor import FactCandidate


class MemorySession:
    """
    Give this to request handlers or agents instead of the engine: it has no tenant or project argument,
    so they cannot reach other scopes through it. Authenticating the caller and choosing the scope
    remain the application's job.
    """

    def __init__(self, engine: Any, tenant_id: str, user_id: str, project_id: Optional[str] = None) -> None:
        if not tenant_id or not user_id:
            raise ValueError("a session needs a non-empty tenant_id and user_id")
        self._engine, self.tenant_id, self.user_id, self.project_id = engine, tenant_id, user_id, project_id

    def ingest(self, conversation_id: str, role: str, content: str, **extra: Any) -> Event:
        for reserved in ("tenant_id", "user_id", "project_id"):
            if reserved in extra:
                raise ValueError(f"{reserved} is fixed by the session")
        self._check_conversation(conversation_id)
        return self._engine.ingest(self.tenant_id, self.user_id, conversation_id, role, content,
                                   project_id=self.project_id, **extra)

    def commit_fact_candidate(self, candidate: FactCandidate, conversation_id: Optional[str] = None) -> Fact:
        return self._engine.commit_fact_candidate(self.tenant_id, self.user_id, candidate,
                                                  project_id=self.project_id, conversation_id=conversation_id)

    async def retrieve(self, query: str) -> Dict[str, Any]:
        return await self._engine.retrieve(self.tenant_id, query, project_id=self.project_id)

    async def build_context(self, conversation_id: str, query: Optional[str] = None,
                            **extra: Any) -> Tuple[List[Dict[str, str]], ContextManifest]:
        if "project_id" in extra or "tenant_id" in extra:
            raise ValueError("tenant_id and project_id are fixed by the session")
        self._check_conversation(conversation_id)
        return await self._engine.build_context(self.tenant_id, conversation_id, query=query,
                                                project_id=self.project_id, **extra)

    async def close_episodes(self, conversation_id: str) -> List[Episode]:
        self._check_conversation(conversation_id)
        return await self._engine.close_episodes(self.tenant_id, conversation_id)

    def delete_event(self, event_id: str) -> DeletionReceipt:
        """Deletes a message, the summaries quoting it, and the facts derived from it."""
        event = self._engine.event_store.get_event(self.tenant_id, event_id)
        if event is None or (self.project_id and event.project_id != self.project_id):
            return DeletionReceipt(memory_id=event_id, tenant_id=self.tenant_id, success=False,
                                   errors=["not found in this scope"])
        propagator = DeletionPropagator(event_store=self._engine.event_store, dual_index=self._engine.dual_index)
        receipt = propagator.delete(event_id, self.tenant_id)
        derived = self._engine.fact_store.facts_citing(self.tenant_id, event_id)
        for fact_id in derived:
            self._engine.fact_store.tombstone(fact_id, self.tenant_id)
        receipt.cascaded_ids.extend(derived)
        return receipt

    def _check_conversation(self, conversation_id: str) -> None:
        """A project session may only use conversations that belong to its project (or are new)."""
        if not self.project_id:
            return
        if self._engine.event_store.has_other_project(self.tenant_id, conversation_id, self.project_id):
            raise PermissionError(f"conversation '{conversation_id}' belongs to another project")
