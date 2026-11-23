"""Dual search index: summary embeddings and full-text fallback to original events."""

import math
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import EmbeddingProvider


class DualEpisodeIndex:
    """
    Maintains dual search projections:
    1. Dense vector + lexical search over episode summaries.
    2. Exact-token / full-text fallback over original canonical events (Depth D3).
    """

    def __init__(self, embedding_provider: EmbeddingProvider) -> None:
        self.embedding_provider = embedding_provider
        self._episodes: Dict[str, Episode] = {}
        self._summary_vectors: Dict[str, List[float]] = {}
        self._original_events: Dict[str, Event] = {}

    async def index_episode(self, episode: Episode) -> None:
        """Indexes an episode summary with embeddings and metadata."""
        self._episodes[episode.episode_id] = episode
        batch = await self.embedding_provider.embed([episode.summary_text], purpose="index_summary")
        if batch.vectors:
            self._summary_vectors[episode.episode_id] = batch.vectors[0]

    def index_raw_event(self, event: Event) -> None:
        """Indexes an immutable canonical event for exact keyword / token fallback."""
        self._original_events[event.event_id] = event

    async def search_episodes(
        self,
        tenant_id: str,
        query: str,
        k: int = 5,
    ) -> List[Tuple[Episode, float]]:
        """Dense similarity search over indexed episode summaries."""
        if not self._summary_vectors:
            return []

        q_batch = await self.embedding_provider.embed([query], purpose="search_query")
        if not q_batch.vectors:
            return []
        q_vec = q_batch.vectors[0]

        scored: List[Tuple[Episode, float]] = []
        for ep_id, ep in self._episodes.items():
            if ep.tenant_id != tenant_id:
                continue
            vec = self._summary_vectors.get(ep_id)
            if vec:
                sim = self._cosine_similarity(q_vec, vec)
                scored.append((ep, sim))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:k]

    def fallback_search_original_events(
        self,
        tenant_id: str,
        exact_token: str,
    ) -> List[Event]:
        """Depth D3 fallback: retrieves raw canonical events matching exact tokens or identifiers."""
        matches: List[Event] = []
        token_lower = exact_token.lower()
        for evt in self._original_events.values():
            if evt.tenant_id != tenant_id:
                continue
            if evt.content and token_lower in evt.content.lower():
                matches.append(evt)
        return matches

    def _cosine_similarity(self, v1: List[float], v2: List[float]) -> float:
        if len(v1) != len(v2) or not v1:
            return 0.0
        dot = sum(a * b for a, b in zip(v1, v2))
        norm1 = math.sqrt(sum(a * a for a in v1))
        norm2 = math.sqrt(sum(b * b for b in v2))
        if norm1 == 0.0 or norm2 == 0.0:
            return 0.0
        return dot / (norm1 * norm2)
