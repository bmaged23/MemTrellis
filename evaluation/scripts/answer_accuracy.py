#!/usr/bin/env python3
"""LIVE end-to-end answer test on a LongMemEval-S sample: exact messages vs summaries.

Usage:  GROQ_API_KEY=... python evaluation/scripts/answer_accuracy.py <dataset.json> <embedding model> [questions]

Sessions are ranked with the cached vectors from longmemeval_retrieval.py (same code path as DualEpisodeIndex);
the top 3 are then given to the answering model either as the 5 most relevant ORIGINAL messages
("exact") or as LLM SUMMARIES ("summary"). An LLM judges the answers. Not the official LongMemEval
protocol (which uses a GPT-4o judge). Results are saved per question, so a rerun resumes.
"""

import asyncio
import hashlib
import json
import os
import random
import sys
import time
import urllib.error
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.core.models import Event  # noqa: E402
from agent_memory.core.parsing import parse_json_object  # noqa: E402
from agent_memory.core.protocols import GenerationRequest  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations import openai_compat  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402
from agent_memory.retrieval.context_builder import format_evidence  # noqa: E402
from agent_memory.stm.summarizer import EpisodeSummarizer  # noqa: E402

BASE = "https://api.groq.com/openai/v1"
MODELS = {"answer": "qwen/qwen3.8-27b", "summary": "openai/gpt-oss-20b", "judge": "openai/gpt-oss-120b"}
TOP_SESSIONS, EXACT_K, SESSION_CHARS = 3, 5, 7000
MESSAGE_CHARS = 4800  # only guards the provider's per-minute token limit; typical messages are not cut
ANSWER_PROMPT = (
    "You answer a user's question using the memory of your past conversations with them, shown below.\n"
    "- Use the details and dates in the memory; work out durations, counts or the latest value when needed.\n"
    "- When statements conflict, the more recent one is current.\n"
    "- For requests for suggestions, tailor them to what the memory says about the user.\n"
    "- If the memory does not contain the information needed, say you don't know. Never invent facts about the user.\n"
    "Be brief."
)
CACHE_TAG = "vectors-Qwen3-Embedding-0.6B-1024"
# retrieval settings per original-message arm: (sessions searched, messages sent, bonus for user messages)
EXACT_ARMS = {"exact": (TOP_SESSIONS, EXACT_K, 0.0), "improved": (5, 10, 0.05)}


class Quota(RuntimeError):
    pass


def patient_transport(url, headers, body):
    """Waits out per-minute rate limits; gives up on long (daily) ones."""
    for _ in range(12):
        try:
            return openai_compat._urllib_transport(url, headers, body)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503):
                raise
            wait = float(exc.headers.get("retry-after") or 20)
            if wait > 180:
                raise Quota(f"{body['model']}: rate limit asks to wait {wait:.0f}s") from exc
            time.sleep(wait + 1)
    raise Quota(f"{body['model']}: still rate limited after retries")


class Model:
    def __init__(self, role, key, max_tokens):
        self.budget = openai_compat.BudgetTriplet(max_requests=600, max_tokens=700_000, max_estimated_spend_usd=5.0)
        self.llm = openai_compat.OpenAICompatibleLLM(BASE, MODELS[role], key, self.budget, enabled=True,
                                                     transport=patient_transport)
        self.max_tokens, self.failure = max_tokens, None

    async def capabilities(self):
        return await self.llm.capabilities()

    async def generate(self, request):
        try:
            return await self.llm.generate(GenerationRequest(messages=request.messages, temperature=0.0,
                                                             max_tokens=self.max_tokens))
        except Exception as exc:
            self.failure = exc  # the summarizer swallows errors; remember them so no result is corrupted
            raise

    async def ask(self, prompt):
        return (await self.generate(GenerationRequest(messages=[{"role": "user", "content": prompt}]))).content or ""


class Cached:
    def __init__(self, docs, queries, embedder):
        self.docs, self.queries, self.embedder = docs, queries, embedder

    async def metadata(self):
        return await self.embedder.metadata()

    async def embed(self, texts, *, purpose=""):
        if purpose in ("index_summary", "search_query"):
            return await self.embedder.embed(texts, purpose=purpose) if purpose == "search_query" else self._docs(texts)
        return await self.embedder.embed(texts, purpose=purpose)

    def _docs(self, texts):
        from agent_memory.core.protocols import EmbeddingBatch

        vectors = [self.docs[hashlib.sha1(t.encode()).hexdigest()] for t in texts]
        return EmbeddingBatch(vectors=vectors, model="cached", dimension=len(vectors[0]))


def fresh_sample(data, n):
    """Questions used neither to write the answer instructions nor to choose the retrieval method."""
    import evidence_selection

    used = {x["question_id"] for x in sample(data, 50)}
    rest = [x for x in data if x["question_id"] not in used and not x["question_id"].endswith("_abs")
            and any(m.get("has_answer") for s in x["haystack_sessions"] for m in s)]
    random.Random(23).shuffle(rest)  # same split as evidence_selection.py
    unseen = rest[evidence_selection.DEV_SIZE:]
    unseen += [x for x in data if x["question_id"].endswith("_abs") and x["question_id"] not in used]
    return sample(unseen, n)


def sample(data, n):
    """Interleaves question types (and ~10% abstention), so a partial run stays balanced."""
    rng = random.Random(11)
    groups = defaultdict(list)
    for x in data:
        groups["abstention" if x["question_id"].endswith("_abs") else x["question_type"]].append(x)
    for g in groups.values():
        rng.shuffle(g)
    order, names = [], sorted(groups)
    while len(order) < n:
        for name in names:
            if groups[name] and len(order) < n:
                order.append(groups[name].pop())
    return order


async def run_question(x, arm, vectors, embedder, models, summary_dir):
    from agent_memory.core.models import Episode

    sessions = dict(zip(x["haystack_session_ids"], x["haystack_sessions"]))
    dates = dict(zip(x["haystack_session_ids"], x["haystack_dates"]))
    index = DualEpisodeIndex(Cached(vectors, None, embedder))
    for sid, turns in sessions.items():
        text = "\n".join(m["content"] for m in turns if m["role"] == "user")
        await index.index_episode(Episode(sid, "t", "u", sid, sid, "closed", [], text, "now"))
    session_count, message_count, bonus = EXACT_ARMS.get(arm, (TOP_SESSIONS, EXACT_K, 0.0))
    top = [e.episode_id for e, _ in await index.search_episodes("t", x["question"], k=session_count)]
    top.sort(key=dates.get)
    events = {sid: [Event(event_id=f"{sid}:{i}", tenant_id="t", user_id="u", conversation_id=sid, ordinal=i,
                          role=m["role"], content=m["content"], created_at=dates[sid])
                    for i, m in enumerate(sessions[sid])] for sid in top}
    gold_ids = set(x["answer_session_ids"])
    record = {"question_id": x["question_id"], "arm": arm, "abstention": x["question_id"].endswith("_abs"),
              "type": x["question_type"], "gold_sessions_retrieved": len(gold_ids & set(top)),
              "gold_sessions": len(gold_ids)}

    if arm in EXACT_ARMS:
        pool = [e for sid in top for e in events[sid]]
        chosen = {e.event_id for e in await index.rank_events("t", x["question"], pool, message_count,
                                                              user_bonus=bonus)}
        picked = [Event(**{**e.__dict__, "content": (e.content or "")[:MESSAGE_CHARS]})
                  for e in pool if e.event_id in chosen]
        memory = "\n".join(format_evidence(e) for e in picked)
        evidence = {f"{sid}:{i}" for sid, turns in sessions.items() for i, m in enumerate(turns) if m.get("has_answer")}
        record["all_evidence_selected"] = evidence <= chosen if evidence else None
        record["messages_cut"] = sum(len(e.content or "") > MESSAGE_CHARS for e in pool if e.event_id in chosen)
    else:
        parts, fallbacks = [], 0
        for sid in top:
            key = f"{sid}|{SESSION_CHARS}|{MODELS['summary']}"
            saved = summary_dir / (hashlib.sha1(key.encode()).hexdigest() + ".json")
            if saved.exists():
                entry = json.loads(saved.read_text())
            else:
                room, short = SESSION_CHARS, []
                share = max(400, SESSION_CHARS // max(1, len(events[sid])))
                for e in events[sid]:
                    piece = (e.content or "")[:share][:room]
                    room -= len(piece)
                    if piece:
                        short.append(Event(**{**e.__dict__, "content": piece}))
                models["summary"].failure = None
                result = await EpisodeSummarizer(models["summary"]).summarize_events("conversation session", short)
                if models["summary"].failure:
                    raise models["summary"].failure
                entry = {"text": result.summary_text[:3000],
                         "fallback": result.summary_text.startswith(f"{short[0].role}: ")}
                saved.write_text(json.dumps(entry))
            fallbacks += entry["fallback"]
            parts.append(f"[date={dates[sid]}] {entry['text']}")
        memory = "\n".join(parts)
        record["summary_fallbacks"] = fallbacks

    answer = await models["answer"].ask(
        f"{ANSWER_PROMPT}\n\nCurrent date: {x['question_date']}\n\n<memory>\n{memory}\n</memory>\n\n"
        f"Question: {x['question']}")
    answer = answer.split("</think>")[-1].strip()
    rubric = ("The question cannot be answered from the history. The response is correct only if it says the "
              "information is unavailable or points out the false premise, without inventing an answer."
              if record["abstention"] else
              "The response is correct if it conveys the reference answer (for preference questions the "
              "reference describes what a good response should reflect). Extra detail is fine; contradicting "
              "or missing the key fact is incorrect.")
    verdict = await models["judge"].ask(
        f"You grade answers. {rubric}\nReply with only JSON: {{\"correct\": true or false}}\n\n"
        f"Question: {x['question']}\nReference answer: {x['answer']}\nResponse to grade: {answer[:2000]}")
    record.update(correct=parse_json_object(verdict, required_key="correct")["correct"] is True,
                  answer=answer[:800], memory_chars=len(memory))
    return record


async def main(data_path, model_path, n=50, arms=("exact", "summary"), fresh=False):
    import torch

    key = os.environ["GROQ_API_KEY"]
    data = json.loads(Path(data_path).read_text())
    cache = {}
    for shard in (Path(data_path).parent / CACHE_TAG).glob("*.pt"):
        cache.update({k: v.tolist() for k, v in torch.load(shard, weights_only=True).items()})
    embedder = HuggingFaceEmbeddings(model_path, batch_size=4)
    embedder._model.max_seq_length = 1024
    models = {"answer": Model("answer", key, 700), "summary": Model("summary", key, 1500),
              "judge": Model("judge", key, 800)}
    folder = Path(data_path).parent
    summary_dir = folder / "summaries"
    summary_dir.mkdir(exist_ok=True)
    # a changed prompt or setting starts a new progress file, so results are never mixed
    version = hashlib.sha1(f"{ANSWER_PROMPT}|{MODELS}|{TOP_SESSIONS}|{EXACT_K}|{MESSAGE_CHARS}|{SESSION_CHARS}"
                           .encode()).hexdigest()[:8]
    progress = folder / f"answers-{version}-{'fresh-' if fresh else ''}{n}.jsonl"
    done = {}
    if progress.exists():
        done = {(r["question_id"], r["arm"]): r for r in map(json.loads, progress.read_text().splitlines())}
    chosen, stopped, errors = (fresh_sample if fresh else sample)(data, n), {}, []
    # alternate arms question by question, so a stopped run still compares them on the same questions
    for i, x in enumerate(chosen, 1):
        for arm in arms:
            if (x["question_id"], arm) in done or arm in stopped:
                continue
            try:
                record = await run_question(x, arm, cache, embedder, models, summary_dir)
            except (Quota, openai_compat.BudgetExceeded) as exc:
                stopped[arm] = str(exc)
                print(f"STOPPED {arm}: {exc}", flush=True)
                continue
            except Exception as exc:
                errors.append({"question_id": x["question_id"], "arm": arm,
                               "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
                print(f"{arm} {i}/{n} ERROR {errors[-1]['error']}", flush=True)
                continue
            done[(record["question_id"], arm)] = record
            with progress.open("a") as fh:
                fh.write(json.dumps(record) + "\n")
            print(f"{arm} {i}/{n} {record['type']:26} gold {record['gold_sessions_retrieved']}/"
                  f"{record['gold_sessions']} correct={record['correct']} | tokens "
                  + " ".join(f"{k}={m.budget.tokens}" for k, m in models.items()), flush=True)

    def score(sel):
        return {"n": len(sel), "accuracy": round(sum(r["correct"] for r in sel) / len(sel), 3)} if sel else {"n": 0}

    arm_reports = {}
    for arm in arms:
        rows = [done[(x["question_id"], arm)] for x in chosen if (x["question_id"], arm) in done]
        if not rows:
            continue
        groups = defaultdict(list)
        for r in rows:
            groups["abstention" if r["abstention"] else r["type"]].append(r)
        answerable = [r for r in rows if not r["abstention"]]
        arm_reports[arm] = {
            "overall": score(rows), "answerable": score(answerable),
            "abstention": score([r for r in rows if r["abstention"]]),
            "when_all_gold_sessions_retrieved": score(
                [r for r in answerable if r["gold_sessions_retrieved"] == r["gold_sessions"]]),
            "when_all_evidence_messages_selected": score([r for r in answerable if r.get("all_evidence_selected")]),
            "by_type": {k: score(v) for k, v in sorted(groups.items())},
            "mean_memory_chars": round(sum(r["memory_chars"] for r in rows) / len(rows)),
        }
    paired = [x["question_id"] for x in chosen if all((x["question_id"], a) in done for a in arms)]
    report = {
        "label": "LIVE, LongMemEval-S sample, own protocol and LLM judge - not an official score",
        "timestamp": datetime.now(timezone.utc).isoformat(), "models": MODELS, "requested": n,
        "answer_prompt": ANSWER_PROMPT, "stopped": stopped, "errors": errors,
        "settings": {"top_sessions": TOP_SESSIONS, "exact_messages": EXACT_K, "message_chars_cap": MESSAGE_CHARS,
                     "session_chars_summarized": SESSION_CHARS},
        "arms": arm_reports,
        "paired": {"n": len(paired), **{a: sum(done[(q, a)]["correct"] for q in paired) for a in arms}},
        "arm_settings": {a: EXACT_ARMS.get(a) for a in arms}, "fresh_questions": fresh,
        "tokens_this_run": {k: m.budget.tokens for k, m in models.items()},
        "per_question": [done[(x["question_id"], a)] for x in chosen for a in arms
                         if (x["question_id"], a) in done],
    }
    dest = ROOT / "evaluation" / "results" / "answers" / (
        "longmemeval-retrieval-settings-comparison.json" if fresh else "longmemeval-original-messages-sample.json")
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k not in ("per_question", "answer_prompt")}, indent=1))
    return 0 if arm_reports else 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--fresh"]
    sys.exit(asyncio.run(main(args[0], args[1], int(args[2]) if len(args) > 2 else 50,
                              tuple(args[3].split(",")) if len(args) > 3 else ("exact", "summary"),
                              fresh="--fresh" in sys.argv)))
