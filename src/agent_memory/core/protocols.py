"""Protocol definitions for model-neutral and storage-neutral interfaces."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from agent_memory.core.models import Event, Fact, MemoryScope


@dataclass(frozen=True)
class GenerationRequest:
    """Input payload for language model generation."""
    messages: List[Dict[str, str]]
    temperature: float = 0.0
    max_tokens: Optional[int] = None
    response_schema: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class GenerationResult:
    """Structured response from language model generation."""
    content: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelCapabilities:
    """Declared capabilities and limits of a language model adapter."""
    context_window: Optional[int]
    max_output_tokens: Optional[int]
    json_schema_mode: str
    tool_calls: str
    supports_streaming: bool
    privacy_mode: str


@runtime_checkable
class LLMProvider(Protocol):
    """Abstract protocol for text generation providers."""
    async def generate(self, request: GenerationRequest) -> GenerationResult:
        ...

    async def capabilities(self) -> ModelCapabilities:
        ...


@dataclass(frozen=True)
class EmbeddingBatch:
    """Batch of dense vector representations."""
    vectors: List[List[float]]
    model: str
    dimension: int


@dataclass(frozen=True)
class EmbeddingMetadata:
    """Metadata describing an embedding provider."""
    model_name: str
    dimension: int
    max_batch_size: int


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Abstract protocol for vector embedding generation."""
    async def embed(self, texts: List[str], *, purpose: str) -> EmbeddingBatch:
        ...

    async def metadata(self) -> EmbeddingMetadata:
        ...


@runtime_checkable
class TokenCounter(Protocol):
    """Protocol for calculating token counts without invoking remote APIs."""
    def count_text(self, text: str, *, model: str) -> int:
        ...

    def count_messages(self, messages: List[Dict[str, str]], *, model: str) -> int:
        ...


@runtime_checkable
class Clock(Protocol):
    """Protocol for controllable time in tests and replay."""
    def now_utc(self) -> datetime:
        ...


@runtime_checkable
class CanonicalStore(Protocol):
    """Protocol for durable canonical event and state persistence."""
    async def append_event(self, event: Event) -> int:
        ...

    async def commit_fact(self, fact: Fact) -> None:
        ...

    async def get_active_facts(self, scope: MemoryScope) -> List[Fact]:
        ...
