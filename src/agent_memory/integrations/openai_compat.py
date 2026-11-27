"""OpenAI-compatible chat/embedding providers (stdlib only, opt-in, budget-capped).

Safety defaults (ADR-0001 N-06): nothing is sent unless the caller passes ``enabled=True`` or sets
``MEMTRELLIS_CLOUD_ENABLED=true``, and a hard budget triplet halts execution at the first limit reached.
The transport is injectable so tests never touch the network. Wire-format compatibility with any
specific server is NOT verified here beyond the documented /chat/completions and /embeddings shapes.
"""

import asyncio
import json
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from agent_memory import __version__
from agent_memory.core.protocols import (
    EmbeddingBatch,
    EmbeddingMetadata,
    GenerationRequest,
    GenerationResult,
    ModelCapabilities,
)

Transport = Callable[[str, Dict[str, str], Dict[str, Any]], Dict[str, Any]]


class BudgetExceeded(RuntimeError):
    """Raised before a request that would cross any budget limit."""


class CloudDisabled(RuntimeError):
    """Raised when a live call is attempted without explicit opt-in."""


@dataclass
class BudgetTriplet:
    max_requests: int
    max_tokens: int
    max_estimated_spend_usd: float
    usd_per_1k_tokens: float = 0.0
    requests: int = 0
    tokens: int = 0

    @property
    def spend_usd(self) -> float:
        return self.tokens / 1000.0 * self.usd_per_1k_tokens

    def check_before(self, planned_tokens: int) -> None:
        if self.requests + 1 > self.max_requests:
            raise BudgetExceeded(f"max_requests={self.max_requests} reached")
        if self.tokens + planned_tokens > self.max_tokens:
            raise BudgetExceeded(f"max_tokens={self.max_tokens} would be exceeded")
        if (self.tokens + planned_tokens) / 1000.0 * self.usd_per_1k_tokens > self.max_estimated_spend_usd:
            raise BudgetExceeded(f"max_estimated_spend_usd={self.max_estimated_spend_usd} would be exceeded")

    def record(self, used_tokens: int) -> None:
        self.requests += 1
        self.tokens += used_tokens


def _urllib_transport(url: str, headers: Dict[str, str], body: Dict[str, Any]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - explicit opt-in, https URL chosen by caller
        return json.loads(resp.read().decode())


class _Base:
    def __init__(self, base_url: str, model: str, api_key: str, budget: BudgetTriplet,
                 enabled: Optional[bool] = None, transport: Optional[Transport] = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.budget = budget
        self.enabled = enabled if enabled is not None else os.environ.get("MEMTRELLIS_CLOUD_ENABLED") == "true"
        self._transport = transport or _urllib_transport

    def _post(self, path: str, body: Dict[str, Any], planned_tokens: int) -> Dict[str, Any]:
        if not self.enabled:
            raise CloudDisabled("live provider calls require enabled=True or MEMTRELLIS_CLOUD_ENABLED=true")
        self.budget.check_before(planned_tokens)
        # Some API gateways reject urllib's default User-Agent with 403, so identify the client explicitly.
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}",
                   "User-Agent": f"memtrellis/{__version__}"}
        return self._transport(f"{self.base_url}{path}", headers, body)


class OpenAICompatibleLLM(_Base):
    """Implements the ``LLMProvider`` protocol over /chat/completions."""

    async def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities(context_window=None, max_output_tokens=None, json_schema_mode="unverified",
                                 tool_calls="unverified", supports_streaming=False, privacy_mode="remote")

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        planned = sum(len(m.get("content", "")) for m in request.messages) // 4 + (request.max_tokens or 256)
        body: Dict[str, Any] = {"model": self.model, "messages": request.messages, "temperature": request.temperature}
        if request.max_tokens:
            body["max_tokens"] = request.max_tokens
        data = await asyncio.to_thread(self._post, "/chat/completions", body, planned)
        usage = data.get("usage", {})
        used = int(usage.get("total_tokens") or planned)
        self.budget.record(used)
        choice = data["choices"][0]
        return GenerationResult(content=choice["message"]["content"], finish_reason=choice.get("finish_reason", "stop"),
                                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                                completion_tokens=int(usage.get("completion_tokens", 0)))


class OpenAICompatibleEmbeddings(_Base):
    """Implements the ``EmbeddingProvider`` protocol over /embeddings."""

    def __init__(self, *args: Any, dimension: int = 0, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._dimension = dimension

    async def metadata(self) -> EmbeddingMetadata:
        return EmbeddingMetadata(model_name=self.model, dimension=self._dimension, max_batch_size=64)

    async def embed(self, texts: List[str], *, purpose: str = "") -> EmbeddingBatch:
        planned = sum(len(t) for t in texts) // 4 + 1
        data = await asyncio.to_thread(self._post, "/embeddings", {"model": self.model, "input": texts}, planned)
        self.budget.record(int(data.get("usage", {}).get("total_tokens") or planned))
        vectors = [row["embedding"] for row in sorted(data["data"], key=lambda r: r.get("index", 0))]
        if len(vectors) != len(texts):
            raise RuntimeError(f"provider returned {len(vectors)} vectors for {len(texts)} inputs")
        return EmbeddingBatch(vectors=vectors, model=self.model, dimension=len(vectors[0]) if vectors else 0)
