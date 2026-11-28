# Milestone M08 Acceptance Report: STM Retrieval Router & Unified Context Builder

- **Milestone ID**: M08
- **Status**: **ACCEPTED**
- **Date**: 2026-11-23

---

## 1. Summary of Deliverables

1. **Two-Branch STM Retrieval Decision Router**:
   - Implemented `STMRetrievalRouter` in [retrieval_router.py](../../../src/agent_memory/stm/retrieval_router.py).
   - Routes incoming queries across `FACTS_ONLY` (D1), `SUMMARIES_ONLY` (D2), `BOTH` (D2), and `NEITHER` (D1), and escalates to Depth `D3` (Evidence Fallback) when queries demand exact verbatim quotes or technical code tokens.
2. **Unified Context Builder & Dynamic Token Budgeting**:
   - Implemented `UnifiedSTMContextBuilder` in [context_builder.py](../../../src/agent_memory/retrieval/context_builder.py).
   - Protected sections: System instructions and `<mandatory_constraints>` are strictly guaranteed context headroom.
   - Dynamic allocations: Active facts (`<active_facts>`), historical episode summaries (`<historical_episodes>`), Depth D3 raw events (`<original_evidence>`), and recent turns are dynamically packed within `max_context_tokens`.
   - Generates an auditable `ContextManifest` logging used tokens and explicit reasons for any omitted items.
3. **High-Level MemoryEngine Orchestration**:
   - Updated `MemoryEngine` in [engine.py](../../../src/agent_memory/api/engine.py) to unify canonical events, structured facts, episode indexes, and retrieval routing.
4. **Automated Verification**:
   - Added 3 comprehensive test cases in [test_query_routing_and_context.py](../../../tests/retrieval/test_query_routing_and_context.py).
   - All 32 repository unit tests pass in 0.07s offline.

---

## 2. Test Verification

- `PYTHONPATH=src pytest -v tests/retrieval/test_query_routing_and_context.py`:
  - `test_stm_retrieval_router_decisions` -> **PASS**
  - `test_unified_context_builder_budget_and_protection` -> **PASS**
  - `test_memory_engine_end_to_end_retrieval_and_context` -> **PASS**
- Total test suite: **32 passed in 0.07s**.
