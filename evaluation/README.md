# Evaluation

How MemTrellis is measured, what came out, and how to run it again.

> **Read this first.** All numbers come from **this project's own scripts and scorers**. They are not official
> LongMemEval or MemoryAgentBench scores, most measure **retrieval** rather than final answers, and several samples are
> small.

**Contents:** [Layout](#layout) · [Retrieval](#1-retrieval) · [Evidence selection](#2-evidence-selection) ·
[Answers](#3-answer-accuracy) · [Linked facts](#4-linked-facts) · [Query planner and extraction](#5-planner-and-fact-extraction) ·
[Performance](#6-performance-and-reliability) · [Reproduce](#reproduce) · [Gaps](#not-measured)

## Layout

| Folder | Contents |
|---|---|
| [`scripts/`](scripts/) | One script per experiment |
| [`datasets/`](datasets/) | Small first-party test set (public datasets are downloaded separately) |
| [`results/`](results/) | Raw JSON output, grouped by topic |

## 1. Retrieval

<img src="../docs/assets/chart-session-retrieval.svg" alt="All correct sessions in the top 5: BM25 81.9%, hybrid 88.7%, embeddings 92.1%." width="100%">

**LongMemEval-S (cleaned), 470 answerable questions.** Find the sessions that hold the answer among about 50. User turns
only, 1,024 tokens per session (about 2.5% cut), float32, GTX 1660 Ti.

| Search | Any correct @1 | Any correct @5 | All correct @5 | All correct @10 | MRR |
|---|---|---|---|---|---|
| Earlier word matching (replaced) | 0.623 | 0.830 | 0.621 | 0.723 | 0.714 |
| BM25 keyword search | 0.830 | 0.953 | 0.819 | 0.889 | 0.884 |
| **Embedding, with query instruction** | 0.889 | 0.975 | **0.921** | 0.966 | 0.930 |
| Embedding, no instruction | 0.815 | 0.957 | 0.847 | 0.940 | 0.880 |
| Hybrid (embedding + BM25) | 0.896 | 0.966 | 0.887 | 0.945 | 0.931 |

- Embeddings beat BM25: +0.070 to +0.136 on all-correct@5 (95% bootstrap interval).
- Hybrid is **off by default**: worse than embeddings on all-correct@5 (-0.060 to -0.009).

Results: [`longmemeval-sessions.json`](results/retrieval/longmemeval-sessions.json) ·
[`longmemeval-sessions-baseline.json`](results/retrieval/longmemeval-sessions-baseline.json) (before BM25 and hybrid) ·
Script: [`longmemeval_retrieval.py`](scripts/longmemeval_retrieval.py)

**Choosing the embedding model:** a hand-written set of 20 documents and 30 queries. Keyword matching ranked the right
document first for 37.5% of answerable queries; `Qwen3-Embedding-0.6B` for 91.7%. Too small for general claims.
[Results](results/retrieval/paraphrase-set-qwen3-embedding.json) ·
[Data](datasets/paraphrase_retrieval_set.json) · [Script](scripts/compare_search_methods.py)

## 2. Evidence selection

<img src="../docs/assets/chart-evidence-selection.svg" alt="All evidence messages selected: 65.1%, 80.6%, 84.9%." width="100%">

Which method puts **all** the messages that contain the answer in front of the model? 24 settings compared on 150
questions; the winner and baselines confirmed on 278 others.

| Setting (sessions / messages / user boost) | All evidence | Characters sent |
|---|---|---|
| 3 / 5 / 0 (earlier default) | 65.1% | 2,928 |
| 5 / 5 / 0.05 | 69.8% | 2,268 |
| 3 / 10 / 0 | 80.6% | 6,728 |
| **5 / 10 / 0.05 (default)** | **84.9%** | 5,146 |

The user boost was chosen on LongMemEval, where evidence is mostly in user turns.
[Results](results/retrieval/longmemeval-evidence-selection.json) · [Script](scripts/evidence_selection.py)

## 3. Answer accuracy

Top sessions → original messages → `qwen3.8-27b` answers → `gpt-oss-120b` judges.

| Run | Correct | Notes | Results |
|---|---|---|---|
| Same 44 questions, 3 sessions / 5 messages | 36 (82%) | earlier settings | [json](results/answers/longmemeval-retrieval-settings-comparison.json) |
| Same 44 questions, 5 sessions / 10 messages | **39 (89%)** | difference **not significant** (p = 0.45) | (same file) |
| 50 questions, earlier settings | 40 (80%) | instructions were revised on this sample | [json](results/answers/longmemeval-original-messages-sample.json) |

With all evidence selected the model answered correctly far more often than with evidence missing, so retrieval is the
main limit. Judged by a language model that was not checked by hand.
[Script](scripts/answer_accuracy.py)

## 4. Linked facts

<img src="../docs/assets/chart-linked-facts.svg" alt="Linked facts: never 38.8%, always 52.9%, auto 49.4%." width="100%">

**The weakness.** MemoryAgentBench conflict facts: share of questions whose answer text was among the retrieved facts.

| Facts stored | One-step, top 20 | Multi-step, top 10 | Multi-step, top 20 | Multi-step, top 50 |
|---|---|---|---|---|
| 455 | 100% | 37% | 56% | 74% |
| 2,310 | 100% | 21% | 31% | 50% |
| 4,580 | 100% | 17% | 26% | 43% |
| 18,332 | 100% | 13% | 17% | 26% |

**The remedy, and its price** (`multi_step`):

| Setting | Linked facts, top 20 (200 q) | Conversations, all evidence (278 q) |
|---|---|---|
| 0, the default | 32.5% | **84.9%** |
| 1 extra round | 51.0% | 76.3% |
| 2 extra rounds | 52.0% | 75.9% |

**Letting the planner decide** (`multi_step="auto"`, live, `gpt-oss-120b`, 200 held-out questions):

| Questions | never | always | **auto** | switched on |
|---|---|---|---|---|
| Linked facts (85) | 38.8% | 52.9% | **49.4%** | 73 |
| Conversations (86) | 84.9% | 76.7% | **83.7%** | 14 |
| One-step (29) | 100% | 100% | **100%** | 0 |

Results: [conflicts](results/linked-facts/memoryagentbench-conflicts.json) (retrieval figures only) ·
[method selection](results/linked-facts/multi-step-method-selection.json) ·
[library check](results/linked-facts/multi-step-library-check.json) ·
[planner switch](results/linked-facts/multi-step-planner-switch.json)
Scripts: [benchmark](scripts/linked_facts_benchmark.py) · [methods](scripts/multi_step_methods.py) ·
[check](scripts/multi_step_library_check.py) · [switch](scripts/multi_step_planner_switch.py)

## 5. Planner and fact extraction

Small live checks on hand-written cases:

| Check | Result |
|---|---|
| Choosing facts / summaries / exact text (10 cases) | `qwen3.8-27b` 10/10, `gpt-oss-20b` 8/10, phrase rules 5/10 |
| Update versus separate fact (10 cases, also used to adjust the prompt) | 9/10 |
| Model smoke test (`gpt-oss-20b`, `qwen3.8-27b`) | passed on both: [results](results/live-smoke/) |

## 6. Performance and reliability

One 12-CPU WSL2 machine, stand-in models, **measured before automatic indexing and extraction were added**.

| Load | Write p50 / p95 (ms) | Retrieve p95 (ms) |
|---|---|---|
| 100 turns | 0.12 / 0.15 | 0.5 |
| 1,000 turns | 0.12 / 0.15 | 2.4 |
| 10,000 turns | 0.12 / 0.15 | 22 |
| 8 threads sharing one process | 8.5 / 10.9 | 11 |
| 64 KB tool outputs | 0.35 / 0.50 | 38 |

Also checked: cross-tenant probes without leaks, backup and restore keeping deletions.
[Results](results/performance/storage-load-and-recovery.json) · [Script](scripts/storage_performance.py).
Later: vector search at 10,000 items takes 36-39 ms with numpy (275 ms without). HTTP service figures are in the
[API document](../docs/api/README.md#what-was-tested).

## Reproduce

```bash
pip install -e '.[dev,hf,fast]' pyarrow
python evaluation/scripts/storage_performance.py                    # offline

# download LongMemEval-S (cleaned) and MemoryAgentBench from Hugging Face, then:
python evaluation/scripts/longmemeval_retrieval.py  <longmemeval_s_cleaned.json> Qwen/Qwen3-Embedding-0.6B
python evaluation/scripts/evidence_selection.py     <longmemeval_s_cleaned.json> <local model folder>
GROQ_API_KEY=... python evaluation/scripts/answer_accuracy.py <longmemeval_s_cleaned.json> <local model folder> 50
```

Each script's first lines describe its arguments. The scripts that call a hosted model **spend tokens**. Datasets:
[LongMemEval](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) ·
[MemoryAgentBench](https://huggingface.co/datasets/ai-hyz/MemoryAgentBench) (see [notices](../NOTICE.md)).

## Not measured

- Answers produced from summaries instead of original messages.
- Quality in languages other than English.
- Official benchmark protocols, and the other MemoryAgentBench categories.
- Abstention thresholds calibrated on independent data.

More documentation: [usage guide, measured sections](../docs/guides/usage-guide.md) ·
[project status](../docs/project-status.md)
