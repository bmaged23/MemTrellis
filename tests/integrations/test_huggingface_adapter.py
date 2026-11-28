"""Offline contract test of the Hugging Face adapter with a stand-in model (no torch needed)."""

import asyncio

import pytest

from agent_memory.core.protocols import EmbeddingProvider
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings


class _Model:
    def __init__(self, value=1.0):
        self.value, self.prompts = value, []

    def get_sentence_embedding_dimension(self):
        return 2

    def encode(self, texts, prompt="", **kw):
        self.prompts.append(prompt)
        return [[self.value, 0.0] for _ in texts]


def test_query_prefix_applies_to_queries_only():
    m = _Model()
    p = HuggingFaceEmbeddings(model=m)
    assert isinstance(p, EmbeddingProvider)
    asyncio.run(p.embed(["doc"], purpose="index_summary"))
    asyncio.run(p.embed(["q"], purpose="search_query"))
    assert m.prompts[0] == "" and m.prompts[1].startswith("Instruct:")
    assert asyncio.run(p.metadata()).dimension == 2


def test_nan_output_is_rejected():
    with pytest.raises(RuntimeError, match="NaN"):
        asyncio.run(HuggingFaceEmbeddings(model=_Model(float("nan"))).embed(["x"]))
