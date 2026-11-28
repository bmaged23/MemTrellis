# Project status — 2026-11-28

Supersedes the status statements in the M15, M16 and M17 reports, which describe the code as of 2026-11-27.
Published on `main` (last library code commit before the HTTP service: `5c12584`).

## Verification at this commit
| Check | Result |
|---|---|
| Tests | 181 passed (Python 3.14 and 3.10); 3.11, 3.12 and 3.13 passed at earlier commits of this branch |
| `ruff` (line length 120) and `mypy` | clean |
| CI workflow (GitHub Actions) | first run failed on 3.10 (license script); fixed, all 6 jobs passed (`67ad0e5`) |

## Milestones
| Milestone | State | Open |
|---|---|---|
| M00-M14 | as reported, with defects found later and fixed (below) | M14 library adapters for external datasets are stubs |
| M15 reliability | load, recovery and gate tooling delivered | latency numbers predate automatic indexing and extraction; **not re-measured** |
| M16 release | docs, examples, CLI, packaging check, retrieval and answer measurements | no official benchmark scores; no baselines/ablations as the spec lists (B0-B6); source published on GitHub, no release or package index |
| M17 extensions | OpenAI-compatible and Hugging Face adapters, service layer | no research extensions (no evidence of benefit) |

Release gates: G0, G1, G6 passed in the M15 run (G0 now has more protections and tests); **G2-G5 were never evaluated
against declared thresholds**; G7 partly (wheel install checked at M16; not repeated since).

## Added since the M15-M17 reports
Automatic episodes and fact extraction; planned retrieval (facts / summaries / original messages); persisted episodes
and embeddings; BM25; optional hybrid ranking; background indexing; engine-level security and scoped sessions;
language-independent text handling; enforced adaptive query budgets; tenant-separated outbox.

## Significant defects found and fixed after the earlier milestones were accepted
- Deletion propagation only worked against test stubs; tampering checks stopped at 10,000 events.
- Two tenants could not store identical record IDs; one tenant's delete removed another's search entry.
- Prompts used the **oldest** messages of long conversations; every message carried a fixed test date.
- Revising a fact through the engine could crash.
- Retrieved memory was sent as system instructions and could escape its untrusted wrapper.
- Non-spaced scripts were barely counted in token budgets and unsearchable by keyword.
- Rate limits would have permanently skipped messages in fact extraction (found before release of that feature).

## Measurements
Own protocols, not official scores. Raw files in `evaluation/results/`.
| Measurement | Result | File |
|---|---|---|
| LongMemEval-S session retrieval, 470 q | all-gold@5: BM25 0.819, embedding 0.921, hybrid 0.887 | `longmemeval-sessions.json` |
| Evidence-message selection, 278 held-out q | 0.651 -> 0.849 with the new defaults | `longmemeval-evidence-selection.json` |
| Answers, 44 fresh q | old 36 vs new 39 correct (not significant, p = 0.45) | `longmemeval-retrieval-settings-comparison.json` |
| Answers, 50 q (old settings) | 40 correct; instructions were tuned on this sample | `longmemeval-original-messages-sample.json` |

### MemoryAgentBench, Conflict_Resolution (retrieval only)
Own setup (`evaluation/scripts/linked_facts_benchmark.py`): each numbered fact stored as a message, no fact extraction, 100 questions
per text. Share of questions whose reference answer text appears in the retrieved facts (substring match, so chance
matches are possible; it does not show that the newest conflicting fact was used).

| Facts | One-step, top 20 | Multi-step, top 10 | top 20 | top 50 |
|---|---|---|---|---|
| 455 | 100% | 37% | 56% | 74% |
| 2,310 | 100% | 21% | 31% | 50% |
| 4,580 | 100% | 17% | 26% | 43% |
| 18,332 | 100% | 13% | 17% | 26% |

**Finding: questions needing chains of facts are a clear weakness.** Answer accuracy was not measured (10 of 200
answers before a rate limit). Raw file: `memoryagentbench-conflicts.json`.

### Later the same day: faster search and optional multi-step retrieval
- Vector search: 1,090 ms to 36-39 ms per search at 10,000 items with numpy, about 275 ms without (synthetic vectors);
  LongMemEval retrieval scores unchanged.
- `multi_step` (opt-in): chained facts 0.325 -> 0.510 / 0.520 (1 / 2 steps), but conversation evidence recall
  0.849 -> 0.763 / 0.759. Files: `multi-step-method-selection.json`, `multi-step-library-check.json`.

### Planner-controlled multi-step (`multi_step="auto"`), live, `gpt-oss-120b`, 200 held-out questions
Linked facts: never 0.388, always 0.529, auto 0.494. Conversations: 0.849 / 0.767 / 0.837. One-step: 1.000 all.
File: `multi-step-planner-switch.json`. Retrieval only, one planner model.

### HTTP service and Docker image
Built and tested locally; details and what was not tested in `docs/api/README.md`. Not published to any registry.

## Not done
- Service: TLS, rate limiting, per-user authentication, multiple workers, embeddings endpoint test.
- `multi_step="auto"` measured on answers, or with other planner models (partial runs on other models were too small).
- MemoryAgentBench answer accuracy, and its other three categories.
- Summary-based answers measured against original messages (needs about 300k tokens).
- Fact extraction accuracy beyond a 10-case live check (9 right).
- Abstention threshold calibrated per embedding model on independent data.
- Approximate-nearest-neighbour indexing; schema migrations; user authentication; per-agent private memory.
- Quality measurements in languages other than English.
