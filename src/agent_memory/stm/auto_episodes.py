"""Automatic episode creation: turns pending ledger events into summarized, searchable episodes."""

from typing import Dict, List, Optional, Set, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import Clock, TokenCounter
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.storage.sqlite_store import SQLiteEventStore
from agent_memory.stm.summarizer import EpisodeSummarizer, extractive_summary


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

    def note(self, tenant_id: str, conversation_id: str) -> None:
        """Marks a conversation as having events that may need indexing."""
        self._dirty.add((tenant_id, conversation_id))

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
                    created.append(await self._emit(key, group, topic))
                    group, tokens = [], 0
            cursor = page[-1].ordinal + 1
        if group and force:
            created.append(await self._emit(key, group, topic))
            group = []
        if not group:
            self._dirty.discard(key)
        return created

    async def _emit(self, key: Tuple[str, str], events: List[Event], topic: Optional[str]) -> Episode:
        tenant_id, conversation_id = key
        first, last = events[0], events[-1]
        name = topic or conversation_id
        if self.summarizer is None:
            text = extractive_summary(events)
        else:
            text = (await self.summarizer.summarize_events(topic=name, events=events)).summary_text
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
