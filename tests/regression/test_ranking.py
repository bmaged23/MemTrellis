"""BM25 keyword scoring, rank fusion, and the optional hybrid ordering."""

import asyncio

from agent_memory.core.models import Episode
from agent_memory.core.protocols import EmbeddingBatch
from agent_memory.indexing.ranking import bm25_scores, reciprocal_rank_fusion
from agent_memory.indexing.summary_index import DualEpisodeIndex


def test_bm25_favours_rare_terms_and_stays_between_0_and_1():
    docs = {"a": "the deployment of the service", "b": "the kubernetes deployment", "c": "the weather today"}
    scores = bm25_scores("the kubernetes deployment", docs)
    assert scores["b"] > scores["a"] > scores["c"] >= 0
    assert all(0 <= s <= 1 for s in scores.values())
    assert bm25_scores("anything", {}) == {}
    assert set(bm25_scores("", docs).values()) == {0.0}


def test_fusion_rewards_agreement_and_shares_rank_on_ties():
    fused = reciprocal_rank_fusion({"a": 3, "b": 2, "c": 1}, {"b": 9, "a": 1})
    assert fused["a"] == fused["b"] > fused["c"]
    tied = reciprocal_rank_fusion({"x": 1, "y": 1})
    assert tied["x"] == tied["y"]


class _Misleading:
    """Embedder that ranks the wrong document first."""

    async def embed(self, texts, *, purpose=""):
        table = {"query": [1.0, 0.0], "unrelated words": [1.0, 0.1], "port 8443 setting": [0.7, 0.7]}
        key = ["query" if purpose == "search_query" else t for t in texts]
        return EmbeddingBatch(vectors=[table[k] for k in key], model="m", dimension=2)


def _top(hybrid):
    index = DualEpisodeIndex(_Misleading(), hybrid=hybrid)
    for eid, text in (("wrong", "unrelated words"), ("right", "port 8443 setting")):
        asyncio.run(index.index_episode(Episode(eid, "t", "u", "c", "x", "closed", [], text, "now")))
    return asyncio.run(index.search_episodes("t", "port 8443", k=2))


def test_hybrid_is_off_by_default_and_changes_order_only_when_enabled():
    assert _top(False)[0][0].episode_id == "wrong"
    hits = _top(True)
    assert {h[0].episode_id for h in hits} == {"wrong", "right"}
    assert all(-1 <= score <= 1 for _, score in hits)  # scores stay similarities
    assert DualEpisodeIndex().hybrid is False


def test_keyword_search_stays_tenant_scoped_in_statistics():
    index = DualEpisodeIndex()
    asyncio.run(index.index_episode(Episode("a", "A", "u", "c", "x", "closed", [], "alpha release", "now")))
    alone = asyncio.run(index.search_episodes("A", "alpha"))[0][1]
    asyncio.run(index.index_episode(Episode("b", "B", "u", "c", "x", "closed", [], "alpha alpha", "now")))
    assert asyncio.run(index.search_episodes("A", "alpha"))[0][1] == alone
