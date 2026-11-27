"""Automatic fact extraction: turns new conversation turns into reconciled facts."""

import asyncio
import dataclasses
import logging
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from agent_memory.core.models import Event, Fact
from agent_memory.core.protocols import TokenCounter
from agent_memory.stm.fact_extractor import FactCandidate, StructuredFactExtractor
from agent_memory.stm.fact_router import FactIndexingAction, FactIndexingRouter
from agent_memory.storage.fact_store import SQLiteFactStore
from agent_memory.storage.sqlite_store import SQLiteEventStore

logger = logging.getLogger(__name__)

# the model answered, but not with something usable
UNUSABLE_REPLY = (ValueError, KeyError, TypeError, AttributeError)


class AutoFactExtractor:
    """
    Processes each conversation's unprocessed turns in batches (one model request per batch). Only turns
    from `roles` that the indexing router considers substantive are sent. Progress is stored in the
    database. A failed batch stays pending and is retried. Only unusable replies count towards
    `max_attempts`, after which the batch is skipped so it cannot block a conversation; outages and
    rate limits never discard turns. No facts are ever guessed when the model fails.
    """

    PAGE = 500

    def __init__(
        self,
        event_store: SQLiteEventStore,
        fact_store: SQLiteFactStore,
        extractor: StructuredFactExtractor,
        router: FactIndexingRouter,
        token_counter: TokenCounter,
        commit: Callable[[str, str, FactCandidate, Optional[str], str], Fact],
        batch_tokens: int = 1500,
        roles: Sequence[str] = ("user",),
        max_attempts: int = 3,
    ) -> None:
        self.event_store = event_store
        self.fact_store = fact_store
        self.extractor = extractor
        self.router = router
        self.token_counter = token_counter
        self.commit = commit
        self.batch_tokens = batch_tokens
        self.roles = tuple(roles)
        self.max_attempts = max_attempts
        self._dirty: Set[Tuple[str, str]] = set()
        self._attempts: Dict[Tuple[str, str, int], int] = {}
        self._lock: Optional[Tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = None

    def note(self, tenant_id: str, conversation_id: str) -> None:
        self._dirty.add((tenant_id, conversation_id))

    def pending_tenants(self) -> List[str]:
        return sorted({t for t, _ in self._dirty})

    async def flush(self, tenant_id: str, conversation_id: Optional[str] = None) -> List[Fact]:
        """Extracts facts from everything pending for the tenant (or one conversation)."""
        if conversation_id is not None:
            keys = [(tenant_id, conversation_id)]
        else:
            keys = sorted(k for k in self._dirty if k[0] == tenant_id)
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock[0] is not loop:
            self._lock = (loop, asyncio.Lock())
        committed: List[Fact] = []
        async with self._lock[1]:  # one flush at a time, so no turn is extracted twice
            for key in keys:
                committed.extend(await self._flush_one(*key))
        return committed

    async def _flush_one(self, tenant_id: str, conversation_id: str) -> List[Fact]:
        committed: List[Fact] = []
        while True:
            start = self.fact_store.get_extraction_cursor(tenant_id, conversation_id)
            page = self.event_store.replay_events(tenant_id, conversation_id, from_ordinal=start, limit=self.PAGE)
            if not page:
                self._dirty.discard((tenant_id, conversation_id))
                return committed
            batch: List[Event] = []
            tokens, last = 0, start
            for event in page:
                if event.role in self.roles and self.router.route_turn(event)[0] != FactIndexingAction.NO_OP:
                    size = self.token_counter.count_text(event.content or "", model="")
                    if batch and tokens + size > self.batch_tokens:
                        break
                    batch.append(event)
                    tokens += size
                last = event.ordinal
            if batch:
                result = await self._extract(tenant_id, conversation_id, batch)
                if result is None:
                    return committed  # still pending
                committed.extend(result)
            self.fact_store.set_extraction_cursor(tenant_id, conversation_id, last + 1)

    async def _extract(self, tenant_id: str, conversation_id: str, batch: List[Event]) -> Optional[List[Fact]]:
        """Facts committed for the batch, or None if it should be retried later."""
        key = (tenant_id, conversation_id, batch[0].ordinal)
        known = sorted({(f.entity_id, f.attribute) for f in
                        self.fact_store.get_active_facts(tenant_id, project_id=batch[0].project_id)})
        try:
            candidates = await self.extractor.extract_candidates(
                tenant_id, batch[0].user_id, batch, known_keys=known, fallback=False)
        except UNUSABLE_REPLY as exc:
            self._attempts[key] = self._attempts.get(key, 0) + 1
            if self._attempts[key] < self.max_attempts:
                logger.warning("fact extraction failed, will retry (%s: %s)", type(exc).__name__, exc)
                return None
            logger.error("fact extraction failed %d times; skipping %d turns", self._attempts[key], len(batch))
            return []
        except Exception as exc:  # outage, rate limit, budget: nothing is wrong with the turns, keep them
            logger.warning("fact extraction unavailable, turns stay pending (%s: %s)", type(exc).__name__, exc)
            return None
        facts = []
        by_id = {e.event_id: e for e in batch}
        for candidate in candidates:
            # the call took time: ignore evidence deleted meanwhile
            alive = [i for i in candidate.source_event_ids if self.event_store.get_event(tenant_id, i)]
            if not alive:
                continue
            source = by_id[alive[0]]
            facts.append(self.commit(tenant_id, source.user_id,
                                     dataclasses.replace(candidate, source_event_ids=alive),
                                     source.project_id, conversation_id))
        return facts
