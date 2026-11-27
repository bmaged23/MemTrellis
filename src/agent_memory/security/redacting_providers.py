"""Provider wrappers that redact personal data before any text leaves the process."""

import dataclasses
from typing import Any, List

from agent_memory.core.protocols import EmbeddingBatch, GenerationRequest, GenerationResult
from agent_memory.security.pii_redactor import PIIRedactor


class RedactingLLM:
    def __init__(self, inner: Any, redactor: PIIRedactor) -> None:
        self.inner, self.redactor = inner, redactor

    async def capabilities(self) -> Any:
        return await self.inner.capabilities()

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        return await self.inner.generate(
            dataclasses.replace(request, messages=self.redactor.redact_dict(request.messages))
        )


class RedactingEmbeddings:
    def __init__(self, inner: Any, redactor: PIIRedactor) -> None:
        self.inner, self.redactor = inner, redactor

    async def metadata(self) -> Any:
        return await self.inner.metadata()

    async def embed(self, texts: List[str], *, purpose: str = "") -> EmbeddingBatch:
        return await self.inner.embed([self.redactor.redact(t).redacted_text for t in texts], purpose=purpose)
