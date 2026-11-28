# Milestone M10 Acceptance Report: LTM Retrieval, Temporal & Graph Expansion

- **Milestone ID**: M10
- **Status**: **ACCEPTED**
- **Date**: 2026-11-23

---

## 1. Summary of Deliverables

1. **LTM Retrieval Engine**:
   - Implemented `LTMRetriever`, `LTMRetrievalResult`, and `RetrievalExplanation` in [retrieval.py](../../../src/agent_memory/ltm/retrieval.py).
   - Resolves entity aliases (e.g. `"pg"`, `"postgres"` -> `"postgresql"`).
   - Generates per-record explanation traces capturing match strategy, confidence, relation hops, and temporal validity tags.
2. **Relational Graph Expansion**:
   - Traverses directional `depends_on` relationships: querying a service automatically retrieves dependent sub-configurations without requiring explicit user mention.
3. **Scope-Safe Ambiguous Query Rewriting**:
   - Disambiguates pronouns (`"its"`, `"the db"`) using active project entities without leaking out-of-scope data across projects.
4. **MemoryCaseBench Synthetic Fixtures**:
   - Added first-party evaluation fixtures in [case_bench.py](../../../src/agent_memory/evaluation/case_bench.py) covering `TIME-01` (temporal as-of query), `REL-01` (relational graph expansion), and `MS-01` (multi-session recall).
5. **Automated Verification**:
   - Added 3 test cases in [test_long_term_retrieval.py](../../../tests/retrieval/test_long_term_retrieval.py).
   - All 39 repository unit tests pass in 0.08s offline.

---

## 2. Test Verification

- `PYTHONPATH=src pytest -v tests/retrieval/test_long_term_retrieval.py`:
  - `test_ltm_retriever_aliases_and_graph_expansion` -> **PASS**
  - `test_ambiguous_query_rewriting` -> **PASS**
  - `test_memory_case_bench_fixtures` -> **PASS**
- Total test suite: **39 passed in 0.08s**.
