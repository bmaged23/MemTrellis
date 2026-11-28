# Milestone M11 Acceptance Report: Adaptive Routing & Deep Retrieval (Level 5)

- **Milestone ID**: M11
- **Status**: **ACCEPTED**
- **Date**: 2026-11-23

---

## 1. Summary of Deliverables

1. **Adaptive Multi-Stage Pipeline**:
   - Implemented `AdaptiveRetriever` and `RetrievalStage` in [adaptive_router.py](../../../src/agent_memory/retrieval/adaptive_router.py).
   - Stage 1: Fast-Path Exact Match — immediately returns cached exact key facts without embedding model latency or token cost.
   - Stage 2: Hybrid Search (RRF) — retrieves dense vectors and lexical candidates.
   - Stage 3: Deep Evidence Escalation — searches raw canonical events for exact technical details (commit hashes, quotes, code).
2. **Abstention on Inadequate Evidence**:
   - Explicitly flags `abstain=True` when candidate scores fall below `abstention_threshold`, preventing hallucinations on unknown or unrecorded information.
3. **Query Budgeting & Resource Bounds**:
   - Implemented `QueryBudget` enforcing latency and token ceilings.
4. **Counterfactual Traces & Ablation Bypass**:
   - Generates `CounterfactualPathRecord` detailing latency and candidate counts for skipped branches.
   - Supports `bypass_routing=True` allowing ablation comparisons against non-adaptive baselines.
5. **Automated Verification**:
   - Added 4 new test cases in [test_adaptive_retrieval.py](../../../tests/retrieval/test_adaptive_retrieval.py).
   - All 43 repository unit tests pass in 0.09s offline.

---

## 2. Test Verification

- `PYTHONPATH=src pytest -v tests/retrieval/test_adaptive_retrieval.py`:
  - `test_adaptive_fast_path_early_exit` -> **PASS**
  - `test_adaptive_evidence_escalation` -> **PASS**
  - `test_adaptive_abstention_on_inadequate_evidence` -> **PASS**
  - `test_ablation_bypass_routing` -> **PASS**
- Total test suite: **43 passed in 0.09s**.
