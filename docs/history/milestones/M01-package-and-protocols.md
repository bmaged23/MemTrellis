# Milestone M01 Acceptance Report

- **Milestone ID**: M01
- **Status**: ACCEPTED
- **Commit**: `5d6cd65`

## Completed Deliverables

1. **Packaging**: Created `pyproject.toml` with module path in `src/agent_memory/`.
2. **Core Domain Models**: Implemented `Event`, `Fact`, `Episode`, `Relation`, `IndexJob`, and `MemoryScope` in `agent_memory.core.models`.
3. **Protocols**: Declared runtime checkable interfaces for `LLMProvider`, `EmbeddingProvider`, `TokenCounter`, `Clock`, and `CanonicalStore` in `agent_memory.core.protocols`.
4. **Deterministic Mock Implementations**: Added `FakeClock`, `FakeTokenCounter`, `FakeEmbeddingProvider`, and `FakeLLMProvider` in `agent_memory.testing.fakes`.
5. **Testing**: Verified protocol adherence and deterministic offline behavior via unit tests in `tests/tooling/test_protocols_and_fakes.py`. All 5 tests passed with zero external network access.
