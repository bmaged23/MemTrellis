"""Baselines B2 and B3 for Level 2 Episodic Memory evaluation."""

from typing import Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.stm.summarizer import EpisodeSummarizer


class BaselineB2RollingSummary:
    """Baseline B2: Rolling summarization without structured facts."""

    def __init__(self, summarizer: EpisodeSummarizer) -> None:
        self.summarizer = summarizer
        self.rolling_summary_text: str = ""

    async def update(self, events: List[Event]) -> str:
        summary = await self.summarizer.summarize_events(
            topic="Rolling Dialogue",
            events=events,
        )
        self.rolling_summary_text = summary.summary_text
        return self.rolling_summary_text


class BaselineB3SummaryChunkHybrid:
    """Baseline B3: Episode memory with hybrid search and fallback."""

    def __init__(self, dual_index: DualEpisodeIndex) -> None:
        self.dual_index = dual_index

    async def query(
        self,
        tenant_id: str,
        query: str,
        exact_fallback_key: Optional[str] = None,
    ) -> Tuple[List[Episode], List[Event]]:
        episodes_scored = await self.dual_index.search_episodes(tenant_id, query, k=3)
        episodes = [ep for ep, score in episodes_scored]

        fallback_events: List[Event] = []
        if exact_fallback_key:
            fallback_events = self.dual_index.fallback_search_original_events(
                tenant_id, exact_fallback_key
            )

        return episodes, fallback_events
