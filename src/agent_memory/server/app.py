"""
HTTP API over ``MemoryEngine``.

Trust model: this is a server-to-server API. An API key identifies a TENANT; the caller (your backend) is trusted
to say which of its users and projects a request is for. End users must not hold keys.

Every handler is ``async`` so all engine and SQLite work happens on one event-loop thread. Run ONE worker process.
"""

import contextlib
import hmac
import logging
from typing import Any, AsyncIterator, Dict, List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from agent_memory import __version__
from agent_memory.api.engine import MemoryEngine
from agent_memory.api.session import MemorySession
from agent_memory.server.config import Settings, build_engine
from agent_memory.stm.fact_extractor import FactCandidate

logger = logging.getLogger("agent_memory.server")

IDENTIFIER = r"^[A-Za-z0-9._@:\-]{1,128}$"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a stray "tenant_id" is rejected, not silently ignored


class Message(_Body):
    user_id: str = Field(pattern=IDENTIFIER)
    conversation_id: str = Field(pattern=IDENTIFIER)
    role: Literal["user", "assistant", "tool"]  # callers cannot write system messages into history
    content: str = Field(min_length=1, max_length=100_000)
    project_id: Optional[str] = Field(default=None, pattern=IDENTIFIER)
    idempotency_key: Optional[str] = Field(default=None, pattern=IDENTIFIER)
    created_at: Optional[str] = Field(default=None, max_length=40)


class ContextRequest(_Body):
    user_id: str = Field(pattern=IDENTIFIER)
    conversation_id: str = Field(pattern=IDENTIFIER)
    query: Optional[str] = Field(default=None, max_length=4_000)
    project_id: Optional[str] = Field(default=None, pattern=IDENTIFIER)
    system_instruction: Optional[str] = Field(default=None, max_length=20_000)


class RetrieveRequest(_Body):
    user_id: str = Field(pattern=IDENTIFIER)
    query: str = Field(min_length=1, max_length=4_000)
    project_id: Optional[str] = Field(default=None, pattern=IDENTIFIER)


class FactRequest(_Body):
    user_id: str = Field(pattern=IDENTIFIER)
    entity: str = Field(min_length=1, max_length=200)
    attribute: str = Field(min_length=1, max_length=200)
    value: Any
    status: Literal["confirmed", "tentative"] = "confirmed"
    source_event_ids: List[str] = Field(min_length=1, max_length=50)
    project_id: Optional[str] = Field(default=None, pattern=IDENTIFIER)


class CloseRequest(_Body):
    user_id: str = Field(pattern=IDENTIFIER)
    project_id: Optional[str] = Field(default=None, pattern=IDENTIFIER)


class _BodyLimit:
    """Rejects oversized requests, including chunked ones that declare no length."""

    def __init__(self, app: Any, limit: int) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            if size > self.limit:
                response = JSONResponse({"detail": "request body too large"}, status_code=413)
                return await response(scope, receive, send)
            if not message.get("more_body"):
                break
        replayed = False

        async def replay() -> Dict[str, Any]:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": b"".join(chunks), "more_body": False}

        await self.app(scope, replay, send)


def _fact(fact: Any) -> Dict[str, Any]:
    return {"fact_id": fact.fact_id, "entity": fact.entity_id, "attribute": fact.attribute, "value": fact.value_json,
            "status": fact.assertion_status, "lifecycle": fact.lifecycle, "revision": fact.revision,
            "observed_at": fact.observed_at, "source_event_ids": fact.source_event_ids}


def _event(event: Any) -> Dict[str, Any]:
    return {"event_id": event.event_id, "conversation_id": event.conversation_id, "role": event.role,
            "content": event.content, "created_at": event.created_at}


def create_app(settings: Settings, engine: Optional[MemoryEngine] = None) -> FastAPI:
    memory = engine or build_engine(settings)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.background:
            memory.start_background_indexing()
        try:
            yield
        finally:
            if memory.auto_episodes:
                memory.auto_episodes.cancel()  # unfinished work resumes from stored progress next start
            memory.close()

    app = FastAPI(title="MemTrellis", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.expose_docs else None, redoc_url=None,
                  openapi_url="/openapi.json" if settings.expose_docs else None)
    app.add_middleware(_BodyLimit, limit=settings.max_body_bytes)
    bearer = HTTPBearer(auto_error=False)
    keys = [(key.encode(), tenant) for key, tenant in settings.api_keys.items()]

    async def tenant(credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> str:
        given = credentials.credentials.encode() if credentials else b""
        found = None
        for key, owner in keys:  # compare with every key so timing does not reveal which one matched
            if hmac.compare_digest(given, key):
                found = owner
        if found is None:
            raise HTTPException(401, "missing or invalid API key", headers={"WWW-Authenticate": "Bearer"})
        return found

    def session(owner: str, user_id: str, project_id: Optional[str]) -> MemorySession:
        return memory.session(owner, user_id, project_id=project_id)

    @app.exception_handler(ValueError)
    async def bad_request(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(PermissionError)
    async def forbidden(_: Request, exc: PermissionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=403)

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.post("/v1/messages", status_code=201)
    async def add_message(body: Message, owner: str = Depends(tenant)) -> Dict[str, Any]:
        if body.created_at:
            from datetime import datetime

            datetime.fromisoformat(body.created_at.replace("Z", "+00:00"))  # ValueError -> 400
        event = session(owner, body.user_id, body.project_id).ingest(
            body.conversation_id, body.role, body.content, idempotency_key=body.idempotency_key,
            created_at=body.created_at)
        return {"event_id": event.event_id, "ordinal": event.ordinal, "created_at": event.created_at}

    @app.post("/v1/context")
    async def context(body: ContextRequest, owner: str = Depends(tenant)) -> Dict[str, Any]:
        messages, manifest = await session(owner, body.user_id, body.project_id).build_context(
            body.conversation_id, query=body.query, system_instruction=body.system_instruction)
        return {"messages": messages, "used_tokens": manifest.used_tokens, "total_budget": manifest.total_budget,
                "included_ids": manifest.included_event_ids, "omitted_ids": manifest.omitted_event_ids,
                "flagged_ids": manifest.flagged_memory_ids}

    @app.post("/v1/retrieve")
    async def retrieve(body: RetrieveRequest, owner: str = Depends(tenant)) -> Dict[str, Any]:
        found = await session(owner, body.user_id, body.project_id).retrieve(body.query)
        return {"depth": found["depth"], "decided_by": found["decided_by"], "linked": found["linked"],
                "facts": [_fact(f) for f in found["facts"]],
                "episodes": [{"episode_id": e.episode_id, "conversation_id": e.conversation_id,
                              "summary": e.summary_text} for e in found["episodes"]],
                "messages": [_event(e) for e in found["fallback_events"]]}

    @app.get("/v1/facts")
    async def facts(project_id: Optional[str] = None, owner: str = Depends(tenant)) -> Dict[str, Any]:
        return {"facts": [_fact(f) for f in memory.fact_store.get_active_facts(owner, project_id=project_id)]}

    @app.post("/v1/facts", status_code=201)
    async def add_fact(body: FactRequest, owner: str = Depends(tenant)) -> Dict[str, Any]:
        for event_id in body.source_event_ids:
            source = memory.event_store.get_event(owner, event_id)
            if source is None or (body.project_id and source.project_id != body.project_id):
                raise HTTPException(404, "a source message was not found in this scope")
        candidate = FactCandidate(body.entity, body.attribute, body.value, "state", body.status,
                                  body.source_event_ids)
        return _fact(session(owner, body.user_id, body.project_id).commit_fact_candidate(candidate))

    @app.post("/v1/conversations/{conversation_id}/close")
    async def close(conversation_id: str, body: CloseRequest, owner: str = Depends(tenant)) -> Dict[str, Any]:
        episodes = await session(owner, body.user_id, body.project_id).close_episodes(conversation_id)
        return {"episodes_created": len(episodes)}

    @app.delete("/v1/messages/{event_id:path}")
    async def delete(event_id: str, user_id: str, project_id: Optional[str] = None,
                     owner: str = Depends(tenant)) -> Dict[str, Any]:
        receipt = session(owner, user_id, project_id).delete_event(event_id)
        if not receipt.success and receipt.errors == ["not found in this scope"]:
            raise HTTPException(404, "message not found in this scope")
        if not receipt.success:
            logger.error("deletion incomplete: %s", receipt.errors)
            raise HTTPException(500, "deletion incomplete; retry")
        return {"deleted": event_id, "also_removed": [i for i in receipt.cascaded_ids if i != event_id]}

    return app
