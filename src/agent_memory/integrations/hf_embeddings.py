"""Local Hugging Face embedding provider (optional extra: ``pip install memtrellis[hf]``).

Works with any sentence-transformers model. Tested with Qwen/Qwen3-Embedding-0.6B, which expects a
one-sentence instruction on QUERIES only; it is added automatically for that family (``query_prefix`` sets
any other model's). torch / sentence-transformers are imported lazily,
so the core package stays dependency-free.
"""

import asyncio
import math
import threading
from typing import Any, List, Optional

from agent_memory.core.protocols import EmbeddingBatch, EmbeddingMetadata

DEFAULT_MODEL = "Qwen/Qwen3-Embedding-0.6B"
QWEN_QUERY_PREFIX = "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"


class HuggingFaceEmbeddings:
    """Implements the ``EmbeddingProvider`` protocol with a locally loaded sentence-transformers model."""

    def __init__(self, model_path: str = DEFAULT_MODEL, device: Optional[str] = None, dtype: Optional[str] = None,
                 batch_size: int = 8, query_prefix: Optional[str] = None, model: Any = None) -> None:
        self.model_path = model_path
        self.batch_size = batch_size
        # None: use Qwen's instruction for Qwen3 embedding models and no prefix for anything else
        if query_prefix is None:
            query_prefix = QWEN_QUERY_PREFIX if "qwen3-embedding" in model_path.lower() else ""
        self.query_prefix = query_prefix
        if model is None:
            try:
                import torch
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depends on the optional extra
                raise ImportError("HuggingFaceEmbeddings needs: pip install 'memtrellis[hf]'") from exc
            device = device or ("cuda" if torch.cuda.is_available() else "cpu")
            # float32 by default: GTX 16-series cards are known to produce NaNs in half precision
            kwargs = {"dtype": getattr(torch, dtype or "float32")}
            model = SentenceTransformer(model_path, device=device, model_kwargs=kwargs)
        self._model = model
        self._lock = threading.Lock()  # background indexing and queries may encode concurrently

    async def metadata(self) -> EmbeddingMetadata:
        return EmbeddingMetadata(model_name=self.model_path,
                                 dimension=int(self._dimension()),
                                 max_batch_size=self.batch_size)

    def _dimension(self) -> int:
        # sentence-transformers renamed this method; support both names
        getter = getattr(self._model, "get_embedding_dimension", None) or self._model.get_sentence_embedding_dimension
        return getter()

    def _encode(self, texts: List[str], prompt: str) -> List[List[float]]:
        with self._lock:
            out = self._model.encode(texts, prompt=prompt, batch_size=self.batch_size, normalize_embeddings=True,
                                     show_progress_bar=False)
        vectors = [[float(x) for x in row] for row in out]
        if any(not math.isfinite(x) for row in vectors for x in row):
            raise RuntimeError("embedding model produced NaN/inf values (try dtype='float32')")
        return vectors

    async def embed(self, texts: List[str], *, purpose: str = "") -> EmbeddingBatch:
        prompt = self.query_prefix if purpose == "search_query" else ""
        vectors = await asyncio.to_thread(self._encode, list(texts), prompt) if texts else []
        return EmbeddingBatch(vectors=vectors, model=self.model_path, dimension=len(vectors[0]) if vectors else 0)
