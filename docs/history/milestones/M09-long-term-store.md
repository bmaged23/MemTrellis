# Milestone M09 Acceptance Report: LTM Scope, Promotion & Persistence Router (Level 4)

- **Milestone ID**: M09
- **Status**: **ACCEPTED**
- **Date**: 2026-11-23

---

## 1. Summary of Deliverables

1. **LTM Promotion Decision Router**:
   - Implemented `LTMPromotionRouter` in [promotion_router.py](../../../src/agent_memory/ltm/promotion_router.py).
   - Routes candidates across `PROMOTE_DURABLE` (confirmed decisions/constraints), `KEEP_TRANSIENT` (tentative proposals/observations), `EXPIRE` (`valid_to` in the past), and `REJECT` (missing source event provenance).
2. **Persistent Cross-Conversation LTM Store**:
   - Implemented `LTMStore` in [persistence.py](../../../src/agent_memory/ltm/persistence.py).
   - Multi-dimensional scoping: strictly enforces `tenant_id`, `project_id`, and `user_id` boundaries.
   - Verified that a fact established in session 1 of `proj_alpha` is readily accessible in session 2 of `proj_alpha`, while completely isolated from `proj_beta`.
3. **Read-Your-Writes & Version Chains in LTM**:
   - Updates atomically supersede predecessor revisions in durable storage, keeping active fact retrieval accurate and current.
4. **Export, Deletion & Provenance Audits**:
   - `export_scope()` outputs portable JSON memory packages.
   - `delete_scope()` immediately soft-deletes records, preventing deleted memories from appearing in retrieval results.
   - `audit_provenance()` verifies that all durable facts are anchored to legitimate canonical events.
5. **Automated Verification**:
   - Added 4 new test cases in [test_long_term_store.py](../../../tests/memory/test_long_term_store.py).
   - All 36 repository unit tests pass in 0.09s offline.

---

## 2. Test Verification

- `PYTHONPATH=src pytest -v tests/memory/test_long_term_store.py`:
  - `test_ltm_promotion_router_decisions` -> **PASS**
  - `test_ltm_store_cross_conversation_and_scoping` -> **PASS**
  - `test_ltm_superseding_and_read_your_writes` -> **PASS**
  - `test_ltm_export_delete_and_provenance_audit` -> **PASS**
- Total test suite: **36 passed in 0.09s**.
