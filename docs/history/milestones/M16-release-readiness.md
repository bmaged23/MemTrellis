# M16 Acceptance Report — Documentation, API Polish and Release Readiness

> **Update 2026-11-28:** this report describes 2026-11-27. Current state: [project-status.md](../../project-status.md).

| Field | Value |
|-------|-------|
| **Status** | ✅ ACCEPTED for *pre-release packaging*; ❌ **public benchmark report NOT delivered** (see below) |
| **Commit** | uncommitted working tree (base `dcdac15`) |
| **Date** | 2026-11-27 |
| **Tests** | 85 passed / 0 failed across the repo at the end of M17 (M16 added 3 engine-fact regressions + 4 example/CLI tests) |

## Delivered
README (quickstart, honest status/limits), `LICENSE` (MIT), `CHANGELOG.md`, `docs/guides/usage-guide.md`, `docs/guides/operations.md`,
`docs/guides/migration.md`, runnable L1/L3/L5 examples, `python -m agent_memory {version,smoke}`, `py.typed`,
`.github/workflows/ci.yml` (matrix test + wheel install job; **never executed here — no GitHub runner was available**),
`tools/check_licenses.py` (stdlib-only SBOM/license check).

## Defect found and fixed
Running the L3 example crashed the engine with `IntegrityError`: tentative proposals against a confirmed fact (REVIEW) and
re-asserted candidates reused an occupied (entity, attribute, revision) slot. `MemoryEngine` now allocates collision-free
revisions (`tests/memory/test_fact_revisions.py`).

## G7 packaging evidence (executed)
- sdist + wheel built with setuptools 78 PEP 517 hooks; wheel installed with `--no-deps` into a **fresh venv**;
  `python -m agent_memory smoke`, `version` and all three examples pass from `/` against the installed copy (not the source tree); `py.typed` shipped.
- `tools/check_licenses.py`: 0 runtime dependencies, 0 non-stdlib imports, MIT consistent.
- **Not done:** `python -m build` / twine check (the `build` package is not installed offline), install on Python 3.10/3.12 (only 3.14 available),
  mypy/ruff runs (not installed), migration/rollback beyond documentation, a reproducible *benchmark* manifest.
  G7 is therefore **partially evidenced**, not fully green.

## Explicit non-deliveries (spec items M16 lists that remain open)
- **Versioned benchmark report with baselines, ablations and confidence intervals: not produced.** The LongMemEval / MemoryAgentBench
  adapters are stubs, no dataset was downloaded or validated, and B0–B6 baselines with bootstrap CIs do not exist. No scores are claimed (G2–G5 stay DEFERRED).
- "External developer can run L5 with configured providers": only with the bundled **fakes**; M17's OpenAI-compatible adapter is untested against a live server.
- `MemoryEngine` still hard-wires `FakeLLMProvider` for fact extraction.

## Next
Needs dataset acquisition + license review before any benchmark claim, a real-provider smoke test under budget, and lint/type-check runs.
