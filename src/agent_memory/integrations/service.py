"""Framework-neutral service layer: plain-dict handlers any web framework or agent toolkit can wrap.

Example (FastAPI, not a dependency of this package)::

    svc = MemoryService(MemoryEngine("memory.db"))
    app.post("/ingest")(lambda body: svc.ingest(**body))
"""

import asyncio
from typing import Any, Dict, List, Optional

from agent_memory.api.engine import MemoryEngine
from agent_memory.security.deletion_propagator import DeletionPropagator


class MemoryService:
    """JSON-in / JSON-out facade. Every call requires an explicit tenant_id."""

    def __init__(self, engine: MemoryEngine) -> None:
        self.engine = engine

    def ingest(self, tenant_id: str, user_id: str, conversation_id: str, role: str, content: str,
               idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        e = self.engine.ingest(tenant_id, user_id, conversation_id, role, content, idempotency_key=idempotency_key)
        return {"event_id": e.event_id, "ordinal": e.ordinal}

    def context(self, tenant_id: str, conversation_id: str, query: Optional[str] = None) -> Dict[str, Any]:
        messages, manifest = asyncio.run(self.engine.build_context(tenant_id, conversation_id, query=query))
        return {"messages": messages, "used_tokens": manifest.used_tokens, "budget": manifest.total_budget,
                "omitted": manifest.omitted_event_ids}

    def delete_event(self, tenant_id: str, event_id: str) -> Dict[str, Any]:
        r = DeletionPropagator(event_store=self.engine.event_store, dual_index=self.engine.dual_index).delete(
            event_id, tenant_id)
        # `success` only means "no layer errored"; `deleted` means the event really existed for this tenant.
        return {"deleted": "event_store" in r.layers_affected, "success": r.success,
                "layers": r.layers_affected, "errors": r.errors}


class ChatMessageHistory:
    """Duck-typed chat history (``messages`` / ``add_message`` / ``clear``) backed by the ledger.

    Shaped after common chat-history interfaces; NOT verified against any LangChain/LangGraph release.
    ``clear`` tombstones events (history disappears from reads; the hash chain stays intact).
    """

    def __init__(self, engine: MemoryEngine, tenant_id: str, user_id: str, conversation_id: str) -> None:
        self.engine, self.tenant_id, self.user_id, self.conversation_id = engine, tenant_id, user_id, conversation_id

    def add_message(self, role: str, content: str) -> None:
        self.engine.ingest(self.tenant_id, self.user_id, self.conversation_id, role, content)

    @property
    def messages(self) -> List[Dict[str, str]]:
        events = self.engine.event_store.recent_events(self.tenant_id, self.conversation_id, limit=10_000)
        return [{"role": e.role, "content": e.content or ""} for e in events]

    def clear(self) -> None:
        propagator = DeletionPropagator(event_store=self.engine.event_store, dual_index=self.engine.dual_index)
        while True:  # page until nothing is left; tombstoned events drop out of the next page
            page = self.engine.event_store.replay_events(self.tenant_id, self.conversation_id, limit=1_000)
            if not page:
                break
            for e in page:
                propagator.delete(e.event_id, self.tenant_id)
