# Milestone M06 Acceptance Report: Structured Fact Extraction & Decision Router (Level 3)

- **Milestone ID**: M06
- **Status**: **ACCEPTED**
- **Date**: 2026-11-23

---

## 1. Summary of Deliverables

1. **Fact Indexing Decision Router**:
   - Implemented `FactIndexingRouter` in [fact_router.py](../../../src/agent_memory/stm/fact_router.py).
   - Decoupled extraction triggers from writes: evaluates turns for `NO_OP` (chitchat/greetings), `EXTRACT_AND_RECONCILE` (explicit decisions/constraints), `FLUSH_CANDIDATES` (task milestones), and `PRE_COMPACTION_REVIEW` (token pressure threshold).
2. **Structured Fact Extraction & Normalization**:
   - Implemented `StructuredFactExtractor` and `FactCandidate` in [fact_extractor.py](../../../src/agent_memory/stm/fact_extractor.py).
   - Normalized keys to lowercase `snake_case` (e.g., `"Vector Database"` -> `"vector_database"`).
   - Preserves assertion status: cleanly separates confirmed user facts (`confirmed`, confidence 1.0) from tentative or inferred statements (`tentative`, confidence 0.6).
   - Links extracted candidates to source event IDs (`source_event_ids`).
3. **Extraction Metric Evaluation**:
   - Built `evaluate_extraction_metrics()` computing Precision, Recall, and F1 score against gold reference sets.
   - Verified deterministic rule-based pattern matching fallback for offline tests.
4. **Automated Verification**:
   - Added 4 new test cases in [test_fact_extraction.py](../../../tests/memory/test_fact_extraction.py).
   - All 26 repository unit tests pass in 0.06s offline.

---

## 2. Test Verification

- `PYTHONPATH=src pytest -v tests/memory/test_fact_extraction.py`:
  - `test_fact_indexing_router_decisions` -> **PASS**
  - `test_fact_extractor_and_normalization` -> **PASS**
  - `test_extraction_precision_recall_metrics` -> **PASS**
  - `test_rule_based_extraction_fallback` -> **PASS**
- Total test suite: **26 passed in 0.06s**.
