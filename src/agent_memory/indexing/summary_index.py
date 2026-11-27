"""Dual search index: summary embeddings and full-text fallback to original events."""

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import EmbeddingProvider


class DualEpisodeIndex:
    """
    Embeddings are OPTIONAL. With no provider (or if the provider fails at query time) episode search
    falls back to lexical token overlap, so the index never requires a model to function.

    Maintains dual search projections:
    1. Dense vector + lexical search over episode summaries.
    2. Exact-token / full-text fallback over original canonical events (Depth D3).
    """

    def __init__(self, embedding_provider: Optional[EmbeddingProvider] = None) -> None:
        self.embedding_provider = embedding_provider
        self._episodes: Dict[str, Episode] = {}
        self._summary_vectors: Dict[str, List[float]] = {}
        self._original_events: Dict[str, Event] = {}

    async def index_episode(self, episode: Episode) -> None:
        """Indexes an episode summary with embeddings and metadata."""
        self._episodes[episode.episode_id] = episode
        if self.embedding_provider is None:
            return
        try:
            batch = await self.embedding_provider.embed([episode.summary_text], purpose="index_summary")
        except Exception:
            return  # episode stays searchable lexically; a re-index can add its vector later
        if batch.vectors:
            self._summary_vectors[episode.episode_id] = batch.vectors[0]

    def index_raw_event(self, event: Event) -> None:
        """Indexes an immutable canonical event for exact keyword / token fallback."""
        self._original_events[event.event_id] = event

    def remove(self, memory_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        Removes an episode or raw event from every projection (deletion propagation), including any
        episode whose evidence cites a removed event, since its summary may quote it. With
        `tenant_id`, only that tenant's records are touched.
        """
        def owned(record: Any) -> bool:
            return tenant_id is None or record.tenant_id == tenant_id

        doomed = [
            ep_id for ep_id, ep in self._episodes.items()
            if owned(ep) and (ep_id == memory_id or any(c.get("event_id") == memory_id for c in ep.claim_evidence))
        ]
        for ep_id in doomed:
            del self._episodes[ep_id]
            self._summary_vectors.pop(ep_id, None)
        removed = bool(doomed)
        event = self._original_events.get(memory_id)
        if event is not None and owned(event):
            del self._original_events[memory_id]
            removed = True
        return removed

    async def search_episodes(
        self,
        tenant_id: str,
        query: str,
        k: int = 5,
    ) -> List[Tuple[Episode, float]]:
        """Dense similarity search over indexed episode summaries."""
        q_vec: Optional[List[float]] = None
        if self.embedding_provider is not None and self._summary_vectors:
            try:
                q_batch = await self.embedding_provider.embed([query], purpose="search_query")
                q_vec = q_batch.vectors[0] if q_batch.vectors else None
            except Exception:
                q_vec = None  # degrade to lexical rather than fail the read

        scored: List[Tuple[Episode, float]] = []
        q_tokens = self._tokens(query)
        for ep_id, ep in self._episodes.items():
            if ep.tenant_id != tenant_id:
                continue
            vec = self._summary_vectors.get(ep_id)
            if q_vec is not None and vec:
                scored.append((ep, self._cosine_similarity(q_vec, vec)))
            else:  # no query vector, or this episode was never embedded: still searchable lexically
                scored.append((ep, self._lexical_score(q_tokens, ep.summary_text)))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:k]

    @staticmethod
    def _tokens(text: str) -> set:
        return {t for t in re.findall(r"\w+", text.lower()) if len(t) > 2}

    def _lexical_score(self, q_tokens: set, doc_text: str) -> float:
        """Fraction of query tokens present in the document (0..1)."""
        if not q_tokens:
            return 0.0
        return len(q_tokens & self._tokens(doc_text)) / len(q_tokens)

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
