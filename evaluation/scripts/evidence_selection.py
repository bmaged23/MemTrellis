#!/usr/bin/env python3
"""Which message-selection method puts the labelled evidence in front of the model? (LongMemEval-S, no LLM.)

Usage:  python evaluation/scripts/evidence_selection.py <dataset.json> <embedding model>

Excludes the 50 questions of the answer sample, then splits the rest into a DEV set (to choose a method)
and a TEST set (reported once, for the chosen methods and the baseline). Metric: share of questions
where ALL messages labelled `has_answer` are among those selected from the top-ranked sessions.
"""

import asyncio
import hashlib
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation" / "scripts"))

import answer_accuracy  # noqa: E402

from agent_memory.indexing.ranking import bm25_scores, reciprocal_rank_fusion  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402

MAX_TOKENS, BATCH_TOKENS, DEV_SIZE = 1024, 4096, 150


def digest(text):
    return hashlib.sha1(text.encode()).hexdigest()


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))  # vectors are normalized


# Each method maps a candidate pool to message indices, best first.
# pool: list of dicts {sim, bm25, session_sim, session, pos, role}
def top(scores, k):
    return sorted(range(len(scores)), key=lambda i: -scores[i])[:k]


def neighbors(pool, i):
    return [j for j in (i - 1, i + 1) if 0 <= j < len(pool) and pool[j]["session"] == pool[i]["session"]]


def similarity(k):
    return lambda pool: top([m["sim"] for m in pool], k)


def hybrid(k):
    def run(pool):
        fused = reciprocal_rank_fusion({i: m["sim"] for i, m in enumerate(pool)},
                                       {i: m["bm25"] for i, m in enumerate(pool) if m["bm25"] > 0})
        return top([fused.get(i, 0.0) for i in range(len(pool))], k)
    return run


def smoothed(k, weight):
    def run(pool):
        return top([m["sim"] + weight * max([pool[j]["sim"] for j in neighbors(pool, i)], default=0.0)
                    for i, m in enumerate(pool)], k)
    return run


def session_prior(k, weight):
    return lambda pool: top([m["sim"] + weight * m["session_sim"] for m in pool], k)


def user_boost(k, bonus):
    return lambda pool: top([m["sim"] + (bonus if m["role"] == "user" else 0.0) for m in pool], k)


def with_replies(k):
    """Best messages, each followed by its partner turn (question + reply), up to k messages."""
    def run(pool):
        chosen = []
        for i in top([m["sim"] for m in pool], len(pool)):
            step = 1 if pool[i]["role"] == "user" else -1
            partner = i + step
            group = [i] + ([partner] if partner in neighbors(pool, i) else [])
            chosen += [j for j in group if j not in chosen]
            if len(chosen) >= k:
                break
        return chosen[:k]
    return run


def per_session(k, minimum):
    """At least `minimum` messages from every candidate session, the rest by similarity."""
    def run(pool):
        order = top([m["sim"] for m in pool], len(pool))
        chosen = []
        for s in dict.fromkeys(m["session"] for m in pool):
            chosen += [i for i in order if pool[i]["session"] == s][:minimum]
        chosen += [i for i in order if i not in chosen]
        return chosen[:k]
    return run


def methods():
    out = {}
    for k in (5, 10):
        out[f"similarity@{k}"] = (3, similarity(k))
        out[f"hybrid@{k}"] = (3, hybrid(k))
        for w in (0.2, 0.5):
            out[f"neighbor{w}@{k}"] = (3, smoothed(k, w))
        for w in (0.3, 1.0):
            out[f"session{w}@{k}"] = (3, session_prior(k, w))
        for b in (0.05, 0.1):
            out[f"user{b}@{k}"] = (3, user_boost(k, b))
        out[f"replies@{k}"] = (3, with_replies(k))
        out[f"per_session1@{k}"] = (3, per_session(k, 1))
        out[f"similarity@{k}_5sessions"] = (5, similarity(k))
        out[f"user0.05@{k}_5sessions"] = (5, user_boost(k, 0.05))
    return out


async def embed_all(provider, texts, folder, purpose):
    import torch

    saved = {}
    for shard in folder.glob("*.pt"):
        saved.update(torch.load(shard, weights_only=True))
    todo = sorted({t for t in texts if digest(t) not in saved}, key=len)
    def cost(t):
        return min(len(t), MAX_TOKENS * 4)

    total, spent, i, start, last = sum(map(cost, todo)), 0, 0, time.perf_counter(), 0.0
    print(f"{len(todo)} {purpose} texts to embed", flush=True)
    while i < len(todo):
        n = 1
        while i + n < len(todo) and n < 32 and (n + 1) * (cost(todo[i + n]) // 3 + 1) <= BATCH_TOKENS:
            n += 1
        chunk, provider.batch_size = todo[i:i + n], n
        try:
            batch = await provider.embed(chunk, purpose=purpose)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            chunk, provider.batch_size = chunk[:1], 1
            batch = await provider.embed(chunk, purpose=purpose)
        new = {digest(t): torch.tensor(v) for t, v in zip(chunk, batch.vectors)}
        torch.save(new, folder / f"{digest(chunk[0])}.pt")
        saved.update(new)
        i += len(chunk)
        spent += sum(map(cost, chunk))
        elapsed = time.perf_counter() - start
        if elapsed - last >= 60 or i == len(todo):
            last = elapsed
            print(f"embedded {i}/{len(todo)} | {100 * spent / total:.0f}% | about "
                  f"{elapsed * (total - spent) / max(spent, 1) / 60:.0f} min left", flush=True)
    return {t: saved[digest(t)].tolist() for t in set(texts)}


async def main(data_path, model_path):
    import torch

    data = json.loads(Path(data_path).read_text())
    used = {x["question_id"] for x in answer_accuracy.sample(data, 50)}
    fresh = [x for x in data if x["question_id"] not in used and not x["question_id"].endswith("_abs")
             and any(m.get("has_answer") for s in x["haystack_sessions"] for m in s)]
    random.Random(23).shuffle(fresh)
    splits = {"dev": fresh[:DEV_SIZE], "test": fresh[DEV_SIZE:]}
    folder = Path(data_path).parent
    session_vectors = {}
    for shard in (folder / answer_accuracy.CACHE_TAG).glob("*.pt"):
        session_vectors.update(torch.load(shard, weights_only=True))
    provider = HuggingFaceEmbeddings(model_path)
    provider._model.max_seq_length = MAX_TOKENS
    queries = {x["question"] for x in fresh}
    query_vectors = {q: v for q, v in zip(sorted(queries),
                                          (await provider.embed(sorted(queries), purpose="search_query")).vectors)}

    prepared = {}
    for x in fresh:
        q = torch.tensor(query_vectors[x["question"]])
        scored = []
        for sid, turns in zip(x["haystack_session_ids"], x["haystack_sessions"]):
            text = "\n".join(m["content"] for m in turns if m["role"] == "user")
            scored.append((float(q @ session_vectors[digest(text)]), sid, turns))
        scored.sort(key=lambda s: -s[0])
        dates = dict(zip(x["haystack_session_ids"], x["haystack_dates"]))
        prepared[x["question_id"]] = (scored[:5], dates)
    texts = [m["content"] for scored, _ in prepared.values() for _, _, turns in scored for m in turns if m["content"]]
    cache_dir = folder / f"message-vectors-{Path(model_path).name}-{MAX_TOKENS}"
    cache_dir.mkdir(exist_ok=True)
    vectors = await embed_all(provider, texts, cache_dir, "index_event")
    tensors = {t: torch.tensor(v) for t, v in vectors.items()}

    all_methods = methods()

    def evaluate(questions, names):
        rows = {n: [] for n in names}
        for x in questions:
            scored, dates = prepared[x["question_id"]]
            gold = {(sid, i) for sid, turns in zip(x["haystack_session_ids"], x["haystack_sessions"])
                    for i, m in enumerate(turns) if m.get("has_answer")}
            q = torch.tensor(query_vectors[x["question"]])
            pools = {}
            for sessions in {all_methods[n][0] for n in names}:
                pool = []
                for session_sim, sid, turns in sorted(scored[:sessions], key=lambda s: dates[s[1]]):
                    for pos, m in enumerate(turns):
                        if m["content"]:
                            pool.append({"sim": float(q @ tensors[m["content"]]), "session_sim": session_sim,
                                         "session": sid, "pos": pos, "role": m["role"], "text": m["content"]})
                keyword = bm25_scores(x["question"], {i: m["text"] for i, m in enumerate(pool)})
                for i, m in enumerate(pool):
                    m["bm25"] = keyword[i]
                pools[sessions] = pool
            for n in names:
                sessions, select = all_methods[n]
                pool = pools[sessions]
                picked = select(pool)
                chosen = {(pool[i]["session"], pool[i]["pos"]) for i in picked}
                rows[n].append({"all": float(gold <= chosen), "type": x["question_type"],
                                "chars": sum(len(pool[i]["text"]) for i in picked)})
        return rows

    def table(rows):
        return {n: {"all_evidence": round(sum(r["all"] for r in v) / len(v), 4),
                    "mean_chars": round(sum(r["chars"] for r in v) / len(v))} for n, v in rows.items()}

    dev = table(evaluate(splits["dev"], list(all_methods)))
    chosen = {k: max((n for n in dev if n.split("@")[1].split("_")[0] == str(k)),
                     key=lambda n: (dev[n]["all_evidence"], -dev[n]["mean_chars"])) for k in (5, 10)}
    names = list(dict.fromkeys(["similarity@5", chosen[5], "similarity@10", chosen[10]]))
    test_rows = evaluate(splits["test"], names)
    rng = random.Random(7)
    intervals = {}
    for n in names[1:]:
        d = [a["all"] - b["all"] for a, b in zip(test_rows[n], test_rows["similarity@5"])]
        boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(5000))
        intervals[f"{n} minus similarity@5"] = [round(sum(d) / len(d), 4), round(boot[125], 4), round(boot[4875], 4)]
    by_type = {t: {n: round(sum(r["all"] for r in test_rows[n] if r["type"] == t)
                            / sum(r["type"] == t for r in test_rows[n]), 3) for n in names}
               for t in sorted({r["type"] for r in test_rows["similarity@5"]})}
    report = {"label": "LongMemEval-S evidence-message recall; questions disjoint from the answer sample",
              "timestamp": datetime.now(timezone.utc).isoformat(), "model": Path(model_path).name,
              "dev_questions": len(splits["dev"]), "test_questions": len(splits["test"]),
              "dev": dev, "chosen_on_dev": chosen, "test": table(test_rows), "test_ci95": intervals,
              "test_by_type": by_type}
    dest = ROOT / "evaluation" / "results" / "retrieval" / "longmemeval-evidence-selection.json"
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2])))
