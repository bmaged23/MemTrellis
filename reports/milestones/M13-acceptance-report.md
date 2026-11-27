# M13 Acceptance Report — Tenant Security, Multi-Agent Scopes, Prompt-Injection Defense & Deletion Propagation

| Field | Value |
|-------|-------|
| **Status** | ✅ ACCEPTED |
| **Commit** | `960125a` |
| **Date** | 2026-11-23 |
| **Tests** | 50 passed / 0 failed (4 new) |

## Components Delivered

### `src/agent_memory/security/acl.py` — `ScopeEnforcer`
- Mandatory `tenant_id` predicate injection — enforcement at the storage query layer, never at prompt level
- Three scopes: `agent_private` (requires `conversation_id`), `shared_project` (tenant-wide), `global_read` (maps to `tenant_id='_global'`)
- `validate_and_inject()` raises `PermissionError` on any cross-tenant attempt
- `assert_no_cross_tenant_leak()` post-retrieval guard raises `SecurityError` on foreign tenant records

### `src/agent_memory/security/pii_redactor.py` — `PIIRedactor`
- Patterns: EMAIL, PHONE_US, SSN, CREDIT_CARD, IP_ADDRESS — extensible via `extra_patterns`
- `redact(text)` → `RedactionResult(redacted_text, redaction_count, categories_hit)`
- `redact_dict(data)` recursively redacts all string values in nested dict/list structures

### `src/agent_memory/security/injection_guard.py` — `PromptInjectionGuard`
- All retrieved memories unconditionally wrapped in `<untrusted_memory id="...">` XML blocks
- **Blocked** (content replaced): `ROLE_ESCALATION`, `PERSONA_OVERRIDE`
- **Flagged only**: `INSTRUCTION_OVERRIDE`, `INSTRUCTION_INJECTION`, `TEMPLATE_INJECTION`, `XML_INJECTION`, `CODE_INJECTION`
- `build_context_block()` assembles full `<retrieved_memories>` container for prompt injection

### `src/agent_memory/security/deletion_propagator.py` — `DeletionPropagator`
- Cascades tombstones across: event_store → fact_store (+ superseding chain) → ltm_store → outbox → dual_index
- Returns `DeletionReceipt` with `layers_affected`, `cascaded_ids`, `success`, `errors`
- `canary_query()` runs post-deletion existence checks on each layer; `CanaryResult.found=True` signals residue

## Test Cases

| Test | Result |
|------|--------|
| `test_cross_tenant_isolation` | ✅ PASS |
| `test_prompt_injection_defense` | ✅ PASS |
| `test_pii_redaction` | ✅ PASS |
| `test_deletion_propagation_and_canary` | ✅ PASS |
