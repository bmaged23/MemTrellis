"""Dual search index: summary embeddings and full-text fallback to original events."""

import math
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import EmbeddingProvider
from agent_memory.indexing.ranking import bm25_scores, reciprocal_rank_fusion


class DualEpisodeIndex:
    """
    Embeddings are OPTIONAL. With no provider (or if the provider fails at query time) episode search
    falls back to BM25 keyword search, so the index never requires a model to function.

    Maintains dual search projections:
    1. Dense vector + lexical search over episode summaries.
    2. Exact-token / full-text fallback over original canonical events (Depth D3).
    """

    def __init__(self, embedding_provider: Optional[EmbeddingProvider] = None, store: Any = None,
                 hybrid: bool = False) -> None:
        """
        store: optional SQLiteEpisodeStore so episodes and vectors survive a restart.
        hybrid: with an embedder, order results by fusing the embedding and BM25 rankings.
        """
        self.hybrid = hybrid
        self.embedding_provider = embedding_provider
        self.store = store
        self._model: Optional[str] = None
        self._event_vectors: Dict[Tuple[str, str], List[float]] = {}
        self._last_query: Optional[Tuple[str, List[float]]] = None
        self._episodes: Dict[str, Episode] = {}
        self._summary_vectors: Dict[str, List[float]] = {}
        self._original_events: Dict[str, Event] = {}
        if store is not None:
            self._episodes = {ep.episode_id: ep for ep in store.load_episodes()}

    async def index_episode(self, episode: Episode) -> None:
        """Indexes an episode summary with embeddings and metadata."""
        self._episodes[episode.episode_id] = episode
        self._summary_vectors.pop(episode.episode_id, None)
        if self.store is not None:
            self.store.save_episode(episode)
        if self.embedding_provider is None:
            return
        try:
            batch = await self.embedding_provider.embed([episode.summary_text], purpose="index_summary")
        except Exception:
            return  # episode stays searchable lexically; a re-index can add its vector later
        if batch.vectors and self._episodes.get(episode.episode_id) is episode:  # not deleted meanwhile
            self._summary_vectors[episode.episode_id] = batch.vectors[0]
            if self.store is not None:
                model = await self._model_name()
                if self._episodes.get(episode.episode_id) is episode:
                    self.store.save_vector(episode.tenant_id, episode.episode_id, model, batch.vectors[0])

    def unembedded_texts(self, tenant_id: str) -> List[str]:
        """Summaries a dense search would still have to embed (for cost estimates)."""
        return [ep.summary_text for ep_id, ep in self._episodes.items()
                if ep.tenant_id == tenant_id and ep_id not in self._summary_vectors]

    def indexed_up_to(self, tenant_id: str, conversation_id: str) -> int:
        """First ledger ordinal of the conversation not yet covered by an episode."""
        ends = [span["end_seq"] + 1 for ep in self._episodes.values()
                if ep.tenant_id == tenant_id and ep.conversation_id == conversation_id for span in ep.source_spans]
        return max(ends, default=0)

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
            if self.store is not None:
                self.store.delete(self._episodes[ep_id].tenant_id, ep_id)
            del self._episodes[ep_id]
            self._summary_vectors.pop(ep_id, None)
        removed = bool(doomed)
        for key in [k for k in self._event_vectors if k[1] == memory_id and tenant_id in (None, k[0])]:
            del self._event_vectors[key]
        if self.store is not None and tenant_id is not None:
            self.store.delete(tenant_id, memory_id)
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
        use_embeddings: bool = True,
    ) -> List[Tuple[Episode, float]]:
        """Dense similarity search over indexed episode summaries."""
        if use_embeddings:
            await self._restore_vectors(tenant_id)
        q_vec: Optional[List[float]] = None
        if use_embeddings and self.embedding_provider is not None and self._summary_vectors:
            try:
                q_vec = await self._query_vector(query)
            except Exception:
                q_vec = None  # degrade to lexical rather than fail the read

        mine = {ep_id: ep for ep_id, ep in self._episodes.items() if ep.tenant_id == tenant_id}
        keyword = bm25_scores(query, {ep_id: ep.summary_text for ep_id, ep in mine.items()})
        dense = {}
        if q_vec is not None:
            dense = {ep_id: self._cosine_similarity(q_vec, self._summary_vectors[ep_id])
                     for ep_id in mine if ep_id in self._summary_vectors}
        # an episode without a vector (or no query vector) is still scored by keywords
        scores = {ep_id: dense.get(ep_id, keyword[ep_id]) for ep_id in mine}
        order = scores
        if self.hybrid and dense:
            order = reciprocal_rank_fusion(dense, {i: v for i, v in keyword.items() if v > 0})
        ranked = sorted(mine, key=lambda i: order.get(i, 0.0), reverse=True)[:k]
        # the returned score is the similarity (not the fused rank score), so thresholds keep their meaning
        return [(mine[i], scores[i]) for i in ranked]

    async def rank_events(self, tenant_id: str, query: str, events: List[Event], k: int,
                          user_bonus: float = 0.0) -> List[Event]:
        """
        The `k` events most relevant to the query, best first: embedding similarity when available
        (event vectors are computed once and stored), BM25 otherwise. `user_bonus` is added to the embedding
        similarity of messages written by the user (it has no effect on keyword-only ranking).
        """
        if not events:
            return []
        scores: Optional[List[float]] = None
        if self.embedding_provider is not None:
            try:
                model = await self._model_name()
                missing = []
                for e in events:
                    key = (tenant_id, e.event_id)
                    if key not in self._event_vectors and self.store is not None:
                        saved = self.store.load_vector(tenant_id, e.event_id, model)
                        if saved:
                            self._event_vectors[key] = saved
                    if key not in self._event_vectors:
                        missing.append(e)
                if missing:
                    batch = await self.embedding_provider.embed([e.content or "" for e in missing],
                                                                purpose="index_event")
                    for e, vector in zip(missing, batch.vectors):
                        self._event_vectors[(tenant_id, e.event_id)] = vector
                        if self.store is not None:
                            self.store.save_vector(tenant_id, e.event_id, model, vector)
                q = await self._query_vector(query)
                if q is None:
                    raise RuntimeError("no query vector")
                scores = [self._cosine_similarity(q, self._event_vectors[(tenant_id, e.event_id)])
                          + (user_bonus if e.role == "user" else 0.0) for e in events]
            except Exception:
                scores = None  # degrade to lexical
        keyword: Dict[int, float] = {}
        if scores is None or self.hybrid:
            keyword = bm25_scores(query, {i: e.content or "" for i, e in enumerate(events)})
        if scores is None:
            order = keyword
        elif self.hybrid:
            order = reciprocal_rank_fusion(dict(enumerate(scores)), {i: v for i, v in keyword.items() if v > 0})
        else:
            order = dict(enumerate(scores))
        ranked = sorted(range(len(events)), key=lambda i: (-order.get(i, 0.0), -i))  # ties: newest first
        return [events[i] for i in ranked[:k]]

    async def _query_vector(self, query: str) -> Optional[List[float]]:
        """Embeds the query once, even when summaries and exact messages are both ranked for it."""
        assert self.embedding_provider is not None  # callers check first
        if self._last_query is None or self._last_query[0] != query:
            batch = await self.embedding_provider.embed([query], purpose="search_query")
            if not batch.vectors:
                return None
            self._last_query = (query, batch.vectors[0])
        return self._last_query[1]

    async def _model_name(self) -> str:
        if self._model is None:
            assert self.embedding_provider is not None  # callers check first
            self._model = (await self.embedding_provider.metadata()).model_name
        return self._model

    async def _restore_vectors(self, tenant_id: str) -> None:
        """Loads stored summary vectors, embedding any that are missing for the current model."""
        if self.store is None or self.embedding_provider is None:
            return
        todo = [ep for ep_id, ep in self._episodes.items()
                if ep.tenant_id == tenant_id and ep_id not in self._summary_vectors]
        if not todo:
            return
        try:
            model = await self._model_name()
            missing = []
            for ep in todo:
                saved = self.store.load_vector(tenant_id, ep.episode_id, model)
                if saved:
                    self._summary_vectors[ep.episode_id] = saved
                else:
                    missing.append(ep)
            if missing:
                batch = await self.embedding_provider.embed([ep.summary_text for ep in missing],
                                                            purpose="index_summary")
                for ep, vector in zip(missing, batch.vectors):
                    self._summary_vectors[ep.episode_id] = vector
                    self.store.save_vector(tenant_id, ep.episode_id, model, vector)
        except Exception:
            return  # those episodes are still searchable lexically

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
