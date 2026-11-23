"""Deterministic mock providers for offline testing and zero-cloud CI."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import hashlib

from agent_memory.core.protocols import (
    Clock,
    EmbeddingBatch,
    EmbeddingMetadata,
    EmbeddingProvider,
    GenerationRequest,
    GenerationResult,
    LLMProvider,
    ModelCapabilities,
    TokenCounter,
)


class FakeClock(Clock):
    """Controllable clock for deterministic tests."""

    def __init__(self, fixed_time: Optional[datetime] = None) -> None:
        self._current_time = fixed_time or datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    def now_utc(self) -> datetime:
        return self._current_time

    def advance_seconds(self, seconds: float) -> None:
        from datetime import timedelta
        self._current_time += timedelta(seconds=seconds)


class FakeTokenCounter(TokenCounter):
    """Deterministic token counter based on whitespace word estimation."""

    def __init__(self, token_to_word_ratio: float = 1.3) -> None:
        self.ratio = token_to_word_ratio

    def count_text(self, text: str, *, model: str = "mock") -> int:
        if not text:
            return 0
        words = len(text.split())
        return max(1, int(words * self.ratio))

    def count_messages(self, messages: List[Dict[str, str]], *, model: str = "mock") -> int:
        total = 0
        for m in messages:
            total += 4  # message envelope overhead
            total += self.count_text(m.get("content", ""), model=model)
        return total


class FakeEmbeddingProvider(EmbeddingProvider):
    """Deterministic pseudo-embeddings generated from text hashes."""

    def __init__(self, dimension: int = 16, model_name: str = "mock-embed-v1") -> None:
        self._dimension = dimension
        self._model_name = model_name
        self.call_count = 0

    async def metadata(self) -> EmbeddingMetadata:
        return EmbeddingMetadata(
            model_name=self._model_name,
            dimension=self._dimension,
            max_batch_size=64,
        )

    async def embed(self, texts: List[str], *, purpose: str = "test") -> EmbeddingBatch:
        self.call_count += len(texts)
        vectors: List[List[float]] = []
        for text in texts:
            # Deterministic pseudo-vector derived from sha256 bytes
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vec = [float(digest[i % len(digest)]) / 255.0 for i in range(self._dimension)]
            # Normalize vector magnitude
            norm = sum(x * x for x in vec) ** 0.5 or 1.0
            vectors.append([x / norm for x in vec])
        return EmbeddingBatch(
            vectors=vectors,
            model=self._model_name,
            dimension=self._dimension,
        )


class FakeLLMProvider(LLMProvider):
    """Deterministic mock LLM providing canned responses or rule-based replies."""

    def __init__(self, canned_response: str = "{\"status\": \"ok\"}") -> None:
        self.canned_response = canned_response
        self.call_count = 0
        self.last_request: Optional[GenerationRequest] = None

    async def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            json_schema_mode="schema_enforced",
            tool_calls="validated",
            supports_streaming=False,
            privacy_mode="local",
        )

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.call_count += 1
        self.last_request = request
        return GenerationResult(
            content=self.canned_response,
            finish_reason="stop",
            prompt_tokens=50,
            completion_tokens=20,
            metadata={"mock": True},
        )
