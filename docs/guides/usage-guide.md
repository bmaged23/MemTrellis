# Guide: STM and LTM workflows

All snippets run offline with the bundled fakes (`agent_memory.testing.fakes`).

## 1. Write path
`MemoryEngine.ingest(tenant, user, conversation, role, content, idempotency_key=...)` appends to the hash-chained ledger.
Messages are stamped with the current UTC time; pass `created_at` (ISO 8601) when importing history.
Re-sending the same `idempotency_key` returns the original event (safe retries). `event_store.verify_integrity(...)`
detects any out-of-band edit.

### Episodes (automatic at level 2+)
New turns are grouped into episodes of about `episode_token_threshold` tokens (default 600), summarized and indexed
the next time a search needs summaries (or in the background, section 3). Call `await engine.close_episodes(tenant)` at the end of a session to index
the partial tail. With `llm_provider` set, the LLM writes the summaries (**this spends tokens**); without it the
summary is the source text. Disable with `auto_episodes=False`. Episodes are stored in the database.
Delete through `DeletionPropagator` so that summaries quoting a deleted event are removed too; events remaining in a
removed episode are not re-summarized automatically.

## 2. Facts (L3)
Build `FactCandidate`s (your extractor, or `StructuredFactExtractor`) and call `engine.commit_fact_candidate`.
- `confirmed` + no existing claim -> `ADD` (active). Any other status stays a `candidate`.
- `confirmed` with a different value -> `SUPERSEDE` (old revision kept, queryable via `get_fact_as_of`).
- `tentative` against a confirmed fact -> `REVIEW` (held as `needs_review`; never overwrites).
- identical value -> `SKIP`.

### Automatic extraction
With `llm_provider` set (level 3+), facts are extracted without any extra code: new turns from `fact_roles` (default:
the user) are sent in batches of up to `fact_batch_tokens`, **which spends tokens**. It happens before facts are read,
on `close_episodes`/`extract_facts`, or in the background (section 3). Each fact cites the turn that states it; existing
keys are offered to the model so updates supersede old values. Outages and rate limits leave turns pending for a later attempt; a batch whose replies are repeatedly unusable is
skipped. Facts are never guessed. Disable with `auto_facts=False`. Model-extracted facts can be wrong or inconsistently named, and anything
a user states can become a fact, so review before relying on them for decisions.
In a 10-case live check of updates versus separate facts (`gpt-oss-20b`, cases also used to adjust the prompt), 9 were
right; the miss left two people holding the same role after a handover, because the model filed each under the person.

## 3. Reading
`await engine.retrieve(tenant, query)` plans which sources the query needs:

| Need | Returned |
|---|---|
| a current value, decision or constraint | `facts` |
| an overview, history or reasons | `episodes` (summaries of the top `top_k`, default 3) |
| precise wording or details | `fallback_events`: up to `exact_k` (default 10) **original messages** from the top `exact_episodes` (default 5) episodes, plus matching recent ones, instead of the summaries. Messages from the user get `user_message_bonus` (default 0.05) added to their similarity |

Phrase rules decide whenever they match. With `llm_provider` set, the model is asked **only when the rules are unsure**
(`query_planner="auto"`). `"llm"` asks the model for nearly every query (slower, spends more tokens, catches cases where
a rule phrase matches but the user wants something else); `"rules"` never asks.

**Background indexing** keeps summarizing and embedding out of the search path:
```python
engine.start_background_indexing()       # inside async code, same thread as ingest
engine.ingest(...)                       # returns immediately; indexing follows
await engine.wait_until_indexed()        # optional, e.g. in tests
await engine.stop_background_indexing()  # on shutdown
```
It runs on your event loop, so it needs a long-running async application and providers that do not block the loop
(the bundled adapters run their work in a thread). A search made before an episode is finished does not see its summary.
With a file `db_path`, messages, episodes and embeddings are all saved and reused after a restart. Stored vectors are
tied to the embedding model's name; changing models re-embeds.
`await engine.build_context(...)` returns `(messages, manifest)`; the manifest lists what was included or omitted and why.

### Questions that need linked facts (`multi_step`)
One search per query often misses later links in a chain. `MemoryEngine(multi_step=1)` searches again with the question
plus each of the best messages found (exact-text retrieval; it also reaches further episodes).
**It is off by default because it hurts ordinary conversation questions.** Turn it on only where questions chain facts.

| `multi_step` | Chained facts: answer text in top 20 (200 q) | Conversations: all evidence in top 10 (278 q) | Time per query* |
|---|---|---|---|
| 0 (default) | 32.5% | **84.9%** | 0.12 s |
| 1 | 51.0% | 76.3% | 0.49 s |
| 2 | 52.0% | 75.9% | 0.83 s |

Own measures (`evaluation/scripts/multi_step_methods.py`, `evaluation/scripts/multi_step_library_check.py`), `Qwen3-Embedding-0.6B`, numpy, one GTX
1660 Ti machine. *Time to rank all facts of the chained-facts texts (455 to 18,332 facts). The engine's extra episode
search was unit-tested but not benchmarked.

#### `multi_step="auto"`: let the planner decide
With a model, `MemoryEngine(llm_provider=..., multi_step="auto")` asks the query planner whether a question needs linked
facts, and uses one extra round (on original messages) only then. Queries settled by phrase rules never get it.

Live test on 200 questions not used to write the instruction (`evaluation/scripts/multi_step_planner_switch.py`, planner
`gpt-oss-120b`, about 550 tokens per question); share of questions where the needed text was retrieved:

| Questions | never | always | **auto** | auto switched on | auto minus never (95% interval) |
|---|---|---|---|---|---|
| Linked facts (85) | 38.8% | 52.9% | **49.4%** | 73 of 85 | +2.4 to +18.8 points |
| Conversations (86) | 84.9% | 76.7% | **83.7%** | 14 of 86 | -3.5 to 0 (one question lost) |
| One-step facts (29) | 100% | 100% | **100%** | 0 of 29 | no change |

It keeps most of the linked-fact gain and nearly all conversation recall. It measures retrieval, not answers, with one
planner model; other models may decide differently. The planner call costs tokens (already made for unsure queries
when a model is configured).

## 4. LTM and adaptive retrieval (L4/L5)
Promote facts with `LTMStore.promote_fact` (see `LTMPromotionRouter` for policy). `AdaptiveRetriever.retrieve_adaptive`
tries exact lookup first, then hybrid search, escalates for verbatim requests, and **abstains** when nothing is relevant.
Pass a `QueryBudget` to enforce limits: `max_tokens` trims returned memory (see `omitted_ids`); `max_latency_ms` falls
back to keyword search if the embedding search takes too long and then skips escalation; `max_cost_usd` skips the
embedding search when its estimate (`usd_per_1k_embedding_tokens`) is higher. `limits_hit` reports what applied. Database
lookups cannot be interrupted, so latency is not a hard guarantee.

## 5. Deletion
`DeletionPropagator.delete(id, tenant)` cascades through events, facts (whole supersession chain), LTM, outbox and the
index; `canary_query` verifies no residue. Deleted rows are tombstoned, so the hash chain stays valid.

## 6. Custom providers
Implement the Protocols in `agent_memory.core.protocols` and pass them in:
`MemoryEngine(llm_provider=..., embedding_provider=...)`. Both are optional.
`commit_fact_candidate` remains available for facts you build yourself.

## 7. Adapting the routers to your users
The query, fact-indexing and evidence routers match trigger phrases; extend them without touching the code:
```python
from agent_memory.core.phrases import RoutingPhrases
phrases = RoutingPhrases().extend(recap=("catch me up",), decision=("we will go with",))
engine = MemoryEngine(phrases=phrases)
```
Pass the same object to `AdaptiveRetriever(phrases=...)`. `PromptInjectionGuard(extra_patterns=[(regex, category)])`
adds injection patterns; the built-in ones only catch the listed phrasings, so extend them for your users' wording.
The rule-based extraction fallback and pronoun rewriting are not configurable yet. Changing the embedding model
affects search ranking only, not any of these.

## 8. Security
- **Retrieved memory is data:** it is sent as a user-role message marked untrusted, with prompt delimiter tags
  escaped. This applies in every language. Suspected injections are listed in `manifest.flagged_memory_ids`;
  `block_injections=True` withholds them. The built-in patterns recognize only certain English phrasings and chat
  markup, so they are a signal, **not** a complete defense; add yours with `guard=PromptInjectionGuard(extra_patterns=...)`.
- **Personal data:** `redact_pii="prompt"` stores originals but redacts what reaches any model;
  `"ingest"` never stores it (irreversible). Built-in patterns: e-mail, card, IPv4, and US-format phone and social
  security numbers. Add your country's formats with `redactor=PIIRedactor(extra_patterns=[(name, regex, replacement)])`.
  Redaction also hides data you may want to recall (such as IP addresses), so it is off by default.
- **Scopes:** hand request handlers or agents `engine.session(tenant, user, project)`; it cannot address any other
  scope, and `session.delete_event` also removes summaries and facts derived from the message. Authenticating users and
  choosing their scope is your application's job. Per-agent private memory is not implemented.

## 9. Your language, model and domain
Storage, search, budgets and memory wrapping work with any text; scripts without spaces are matched by character
pairs. Plug in any `LLMProvider`, `EmbeddingProvider` or `TokenCounter` (the default counter is an estimate). For
non-English users: pick an embedding model that covers their language, extend the router phrases (section 7) or use
`query_planner="llm"`, and extend the security patterns. Retrieval quality has been measured on English benchmarks only
partially representative of real use; measure on your own data.

## 10. Embeddings are optional
- **No embedding provider (the default):** episode search uses BM25 keyword ranking. No model, no network.
- **With a provider:** episode summaries and queries are embedded and ranked by cosine similarity.
- **If the provider fails** (outage, 429, timeout): indexing keeps the episode (lexically searchable) and queries
  fall back to BM25 instead of raising.
- Install `numpy` (`pip install '.[fast]'`) for faster similarity search: about 40 ms instead of 275 ms per search
  over 10,000 stored vectors in a synthetic test; results are the same.
- Changing embedding models: use `EmbeddingMigrationEngine` (see `docs/guides/migration.md`).

### Recommended embedding model: `Qwen/Qwen3-Embedding-0.6B` (1024 dimensions)
```python
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings   # pip install '.[hf]'
engine = MemoryEngine(embedding_provider=HuggingFaceEmbeddings())
```
Measured on English test data with `evaluation/scripts/compare_search_methods.py` on a **small hand-written set** (20 documents, 24 answerable and 6
unanswerable queries; not a public benchmark), GTX 1660 Ti, float32, about 2.3 GB peak GPU memory:

| Search | Recall@1 | Recall@3 | MRR |
|---|---|---|---|
| Earlier word matching | 0.375 | 0.417 | 0.426 |
| Embedding, with query instruction (default) | 0.917 | 1.000 | 0.958 |
| Embedding, `query_prefix=""` | 1.000 | 1.000 | 1.000 |

The no-instruction variant scored higher on this tiny set, but clearly lower on the larger benchmark below, so keep
the default instruction.

#### LongMemEval-S (cleaned): session retrieval, 470 answerable questions
Own scorer (`evaluation/scripts/longmemeval_retrieval.py`), **not official LongMemEval scores**; user turns only, 1,024 tokens per
session (about 2.5% of sessions truncated), float32, GTX 1660 Ti. No answers are generated or judged.

| Search | Any gold @1 | Any gold @5 | All gold @5 | All gold @10 | MRR |
|---|---|---|---|---|---|
| Earlier word matching (since replaced) | 0.623 | 0.830 | 0.621 | 0.723 | 0.714 |
| BM25 (no model) | 0.830 | 0.953 | 0.819 | 0.889 | 0.884 |
| Embedding, with query instruction | 0.889 | 0.975 | 0.921 | 0.966 | 0.930 |
| Embedding, no instruction | 0.815 | 0.957 | 0.847 | 0.940 | 0.880 |
| Hybrid (embedding + BM25 fusion) | 0.896 | 0.966 | 0.887 | 0.945 | 0.931 |

BM25 is now the library's model-free search (it replaced word matching). Hybrid is **off by default**: against
embeddings alone it was no better on any-gold@1 (-0.019 to +0.032) and worse on all-gold@5 (-0.060 to -0.009). It helped
single-session-user questions and hurt preference and multi-session ones. Enable with
`engine.dual_index.hybrid = True` and compare on your data. Results: `evaluation/results/retrieval/longmemeval-sessions.json`.

Embedding minus BM25, paired bootstrap 95% interval: +0.026 to +0.094 (any @1), +0.070 to +0.136 (all @5).
BM25 was still ahead on single-session-user questions (0.938 vs 0.828 any @1).

#### Answer accuracy: 50-question sample (original-message retrieval only)
Live run with `evaluation/scripts/answer_accuracy.py`: top 3 sessions, 5 original messages (with dates and speaker),
`qwen3.8-27b` answers, `gpt-oss-120b` judges. **Own protocol, not an official score**; the answer instructions were
revised after inspecting failures from this same sample, so treat it as slightly optimistic.

| Questions | Correct |
|---|---|
| All 50 | 80% (95% interval 67-89%) |
| 42 answerable | 79% |
| 8 unanswerable | 88% |
| Answerable, all evidence messages retrieved (32) | 91% |
| Answerable, some evidence missing (10) | 40% |

Weakest: temporal reasoning and preferences (4 of 7 each). The summary-based alternative has not been measured.
Results: `evaluation/results/answers/longmemeval-original-messages-sample.json`.

#### Choosing exact-text settings
Evidence selection (`evaluation/scripts/evidence_selection.py`, questions not in the sample above; method chosen on 150, reported on
278 others): share of questions where **all** labelled evidence messages were selected.

| Setting (sessions / messages / user bonus) | All evidence | Mean characters sent |
|---|---|---|
| 3 / 5 / 0 (earlier default) | 65.1% | 2,928 |
| 5 / 5 / 0.05 | 69.8% | 2,268 |
| 3 / 10 / 0 | 80.6% | 6,728 |
| **5 / 10 / 0.05 (default)** | **84.9%** | 5,146 |

Answers on 44 further questions (unused for tuning or selection; 37 answerable, 7 unanswerable), same questions both ways:

| Setting | Correct | Answerable | Unanswerable |
|---|---|---|---|
| 3 / 5 / 0 | 36/44 (82%) | 78% | 7/7 |
| 5 / 10 / 0.05 | 39/44 (89%) | 89% | 6/7 |

The answer difference (5 questions better, 2 worse) is **not statistically significant** (exact McNemar p = 0.45), and
the new setting sent about twice the text. Use `exact_k=5` if cost matters more. The user bonus was chosen on
LongMemEval, where evidence is mostly in user turns; set `user_message_bonus=0` if your users ask about assistant replies.

**Set the abstention threshold for your model.** `AdaptiveRetriever`'s default `abstention_threshold=0.25` is too low
for this one: 5 of 6 unanswerable queries scored above it (6 of 6 without the instruction). On this set the classes
separated at about 0.34 (with instruction; narrow margin) and 0.48 (without). These values were read off the same
queries, so validate them on separate data.
