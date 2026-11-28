"""Every similarity backend gives the same, correct results."""

import asyncio
import math
import random

import pytest

from agent_memory.indexing import vectors
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.storage.episode_store import SQLiteEpisodeStore
from agent_memory.testing.fakes import FakeEmbeddingProvider


def _cosine(a, b):
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


@pytest.fixture(params=["default", "pure_sumprod", "pure_plain"])
def backend(request, monkeypatch):
    if request.param != "default":
        monkeypatch.setattr(vectors, "np", None)
    if request.param == "pure_plain":
        monkeypatch.delattr(math, "sumprod", raising=False)
    return request.param


def test_matches_reference_cosine(backend):
    rng = random.Random(3)
    query = [rng.uniform(-1, 1) for _ in range(64)]
    others = [[rng.uniform(-1, 1) for _ in range(64)] for _ in range(20)] + [[0.0] * 64, [1.0, 2.0]]
    got = vectors.similarities(vectors.prepare(query), [vectors.prepare(v) for v in others])
    expected = [_cosine(query, v) for v in others[:-1]] + [0.0]  # different dimension scores 0
    assert got == pytest.approx(expected, abs=1e-9)
    assert vectors.similarities(vectors.prepare(query), []) == []


def test_batch_saved_vectors_load_back(tmp_path):
    store = SQLiteEpisodeStore(str(tmp_path / "v.db"))
    store.save_vectors("t", "m", [("a", [1.0, 2.0]), ("b", [3.0, 4.0])])
    assert store.load_vector("t", "b", "m") == [3.0, 4.0]
    assert store.load_vector("other", "b", "m") is None
    store.close()


def test_keyword_scoring_is_skipped_when_every_episode_has_a_vector(monkeypatch):
    from agent_memory.core.models import Episode
    from agent_memory.indexing import summary_index

    index = DualEpisodeIndex(FakeEmbeddingProvider())
    asyncio.run(index.index_episode(Episode("e", "t", "u", "c", "x", "closed", [], "text", "now")))
    monkeypatch.setattr(summary_index, "bm25_scores", lambda *a, **k: pytest.fail("keyword scoring not needed"))
    assert asyncio.run(index.search_episodes("t", "query"))[0][0].episode_id == "e"
