"""Automatic episode creation: turns pending ledger events into summarized, searchable episodes."""

import asyncio
import logging
from typing import Awaitable, Callable, Dict, List, Optional, Set, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import Clock, TokenCounter
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.stm.summarizer import EpisodeSummarizer, extractive_summary
from agent_memory.storage.sqlite_store import SQLiteEventStore

logger = logging.getLogger(__name__)


class AutoEpisodeIndexer:
    """
    Groups a conversation's new events into episodes once they reach `token_threshold` tokens.
    With a summarizer the summary is written by the LLM; without one it is the source text itself,
    so no model is required. Events are re-read from the ledger at flush time, so tombstoned events
    are never summarized.

    Progress is derived from the stored episodes, so a restart continues where it stopped.
    """

    PAGE = 500

    def __init__(
        self,
        event_store: SQLiteEventStore,
        dual_index: DualEpisodeIndex,
        token_counter: TokenCounter,
        clock: Clock,
        summarizer: Optional[EpisodeSummarizer] = None,
        token_threshold: int = 600,
    ) -> None:
        self.event_store = event_store
        self.dual_index = dual_index
        self.token_counter = token_counter
        self.clock = clock
        self.summarizer = summarizer
        self.token_threshold = token_threshold
        self._next_ordinal: Dict[Tuple[str, str], int] = {}
        self._dirty: Set[Tuple[str, str]] = set()
        self._noted: Set[str] = set()  # tenants with new turns, even too few to form an episode
        self.after_flush: Optional[Callable[[str], Awaitable[object]]] = None  # extra background work per tenant
        self._lock: Optional[Tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = None
        self._task: Optional[asyncio.Task] = None
        self._wake: Optional[asyncio.Event] = None
        self._idle: Optional[asyncio.Event] = None

    def note(self, tenant_id: str, conversation_id: str) -> None:
        """Marks a conversation as having events that may need indexing."""
        self._dirty.add((tenant_id, conversation_id))
        self._noted.add(tenant_id)
        if self.running and self._idle and self._wake:
            self._idle.clear()
            self._wake.set()

    # -- background mode ---------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Indexes in a task on the current event loop; call from async code on the thread that ingests."""
        if self.running:
            return
        self._wake, self._idle = asyncio.Event(), asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._run())
        self._wake.set()

    async def _run(self) -> None:
        assert self._wake is not None and self._idle is not None  # created by start()
        while True:
            await self._wake.wait()
            self._wake.clear()
            tenants = sorted({t for t, _ in self._dirty} | self._noted)
            self._noted.clear()
            for tenant_id in tenants:
                try:
                    if self.after_flush is not None:
                        await self.after_flush(tenant_id)
                    await self.flush(tenant_id)
                except Exception:  # keep the worker alive; the conversation stays pending and is retried
                    logger.exception("background episode indexing failed")
            if not self._wake.is_set():
                self._idle.set()

    async def wait_idle(self) -> None:
        """Returns once every full episode noted so far has been processed."""
        if self.running and self._idle:
            await self._idle.wait()

    def cancel(self) -> None:
        if self._task is not None:
            if not self._task.get_loop().is_closed():
                self._task.cancel()
            self._task = None

    async def stop(self) -> None:
        await self.wait_idle()
        task = self._task
        self.cancel()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    # -- indexing ----------------------------------------------------------------------------------

    async def flush(self, tenant_id: str, conversation_id: Optional[str] = None, force: bool = False,
                    topic: Optional[str] = None) -> List[Episode]:
        """
        Indexes every full episode for the tenant (or one conversation). `force=True` also closes the
        trailing partial episode, e.g. at the end of a session.
        """
        if conversation_id is not None:
            keys = [(tenant_id, conversation_id)]
        else:
            keys = sorted(k for k in self._dirty if k[0] == tenant_id)
        created: List[Episode] = []
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock[0] is not loop:
            self._lock = (loop, asyncio.Lock())
        async with self._lock[1]:  # one flush at a time, so nothing is summarized twice
            for key in keys:
                created.extend(await self._flush_one(key, force, topic))
        return created

    async def _flush_one(self, key: Tuple[str, str], force: bool, topic: Optional[str]) -> List[Episode]:
        tenant_id, conversation_id = key
        created: List[Episode] = []
        cursor = self._next_ordinal.get(key)
        if cursor is None:  # after a restart, continue after the last stored episode
            cursor = self.dual_index.indexed_up_to(tenant_id, conversation_id)
        group: List[Event] = []
        tokens = 0
        while True:
            page = self.event_store.replay_events(tenant_id, conversation_id, from_ordinal=cursor, limit=self.PAGE)
            if not page:
                break
            for event in page:
                group.append(event)
                tokens += self.token_counter.count_text(event.content or "", model="mock")
                if tokens >= self.token_threshold:
                    episode = await self._emit(key, group, topic)
                    if episode is None:
                        return created  # a source message was deleted meanwhile; retried next flush
                    created.append(episode)
                    group, tokens = [], 0
            cursor = page[-1].ordinal + 1
        if group and force:
            episode = await self._emit(key, group, topic)
            if episode is None:
                return created
            created.append(episode)
            group = []
        if not group:
            self._dirty.discard(key)
        return created

    async def _emit(self, key: Tuple[str, str], events: List[Event], topic: Optional[str]) -> Optional[Episode]:
        tenant_id, conversation_id = key
        first, last = events[0], events[-1]
        name = topic or conversation_id
        if self.summarizer is None:
            text = extractive_summary(events)
        else:
            text = (await self.summarizer.summarize_events(topic=name, events=events)).summary_text
        # summarizing takes time: never store a summary of a message deleted while it was running
        if any(self.event_store.get_event(tenant_id, e.event_id) is None for e in events):
            self._dirty.add(key)
            return None
        episode = Episode(
            episode_id=f"ep:{tenant_id}:{conversation_id}:{first.ordinal}-{last.ordinal}",
            tenant_id=tenant_id,
            user_id=first.user_id,
            conversation_id=conversation_id,
            project_id=first.project_id,
            topic=name,
            status="closed",
            source_spans=[{"start_seq": first.ordinal, "end_seq": last.ordinal}],
            summary_text=text,
            claim_evidence=[{"event_id": e.event_id} for e in events],
            created_at=self.clock.now_utc().isoformat(),
        )
        await self.dual_index.index_episode(episode)
        # advance only after the episode is indexed, so a failure is retried on the next flush
        self._next_ordinal[key] = last.ordinal + 1
        return episode
