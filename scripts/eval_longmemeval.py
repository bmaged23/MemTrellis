#!/usr/bin/env python3
"""Session-level RETRIEVAL evaluation on LongMemEval-S (cleaned). No LLM, no answer generation.

Usage:  python scripts/eval_longmemeval.py <longmemeval_s_cleaned.json> <embedding model path> [limit]

Each haystack session is one episode whose text is its USER turns (assistant turns are not indexed).
Gold evidence is `answer_session_ids`; abstention questions (`_abs`) are skipped. This is our own
script, not the official LongMemEval scorer.
"""

import asyncio
import hashlib
import json
import math
import random
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.core.models import Episode  # noqa: E402
from agent_memory.core.protocols import EmbeddingBatch  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations.hf_embeddings import QWEN_QUERY_PREFIX, HuggingFaceEmbeddings  # noqa: E402

MAX_SEQ_TOKENS = 1024
BATCH_TOKENS = 4096  # padded tokens per batch; keeps a 6 GB GPU out of shared system memory
KS = (1, 3, 5, 10)


class Cached:
    """EmbeddingProvider serving precomputed vectors, so sessions shared by questions are embedded once."""

    def __init__(self, vectors: dict) -> None:
        self.vectors = vectors

    async def embed(self, texts, *, purpose=""):
        out = [self.vectors[(purpose == "search_query", t)] for t in texts]
        return EmbeddingBatch(vectors=out, model="cached", dimension=len(out[0]))


def session_text(session: list) -> str:
    return "\n".join(m["content"] for m in session if m["role"] == "user")


def words(text: str) -> list:
    return re.findall(r"\w+", text.lower())


def bm25(query: str, docs: dict, k1: float = 1.5, b: float = 0.75) -> list:
    toks = {d: Counter(words(t)) for d, t in docs.items()}
    lengths = {d: sum(c.values()) for d, c in toks.items()}
    avg = sum(lengths.values()) / len(lengths) or 1.0
    df = Counter(w for c in toks.values() for w in c)
    scores = {}
    for d, c in toks.items():
        s = 0.0
        for w in set(words(query)):
            if w in c:
                idf = math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * c[w] * (k1 + 1) / (c[w] + k1 * (1 - b + b * lengths[d] / avg))
        scores[d] = s
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


async def ranked_by_index(index: DualEpisodeIndex, query: str, docs: dict) -> list:
    for sid, text in docs.items():
        await index.index_episode(Episode(episode_id=sid, tenant_id="t", user_id="u", conversation_id=sid,
                                          topic=sid, status="closed", source_spans=[], summary_text=text,
                                          created_at="2026-11-27T00:00:00+00:00"))
    hits = await index.search_episodes("t", query, k=len(docs))
    return [(e.episode_id, s) for e, s in hits]


def metrics(ranked: list, gold: set) -> dict:
    # pessimistic tie handling: among equal scores, non-gold documents come first
    ids = [d for d, _ in sorted(ranked, key=lambda x: (-x[1], x[0] in gold))]
    first = next(i for i, d in enumerate(ids, 1) if d in gold)
    out = {"mrr": 1 / first}
    for k in KS:
        top = set(ids[:k])
        out[f"recall_any@{k}"] = float(bool(top & gold))
        out[f"recall_all@{k}"] = float(gold <= top)
    return out


def mean(rows: list) -> dict:
    return {"n": len(rows), **{m: round(sum(r[m] for r in rows) / len(rows), 4) for m in rows[0]}}


async def main(data_path: str, model_path: str, limit: int = 0) -> int:
    import torch

    data = [x for x in json.loads(Path(data_path).read_text()) if not x["question_id"].endswith("_abs")]
    if limit:
        data = random.Random(7).sample(data, limit)
    docs_per_q = [{sid: session_text(s) for sid, s in zip(x["haystack_session_ids"], x["haystack_sessions"])}
                  for x in data]

    provider = HuggingFaceEmbeddings(model_path, batch_size=16)
    provider._model.max_seq_length = MAX_SEQ_TOKENS
    unique = sorted({t for d in docs_per_q for t in d.values()}, key=len)
    cache_dir = Path(data_path).parent / f"vectors-{Path(model_path).name}-{MAX_SEQ_TOKENS}"
    cache_dir.mkdir(exist_ok=True)
    saved = {}
    for shard in cache_dir.glob("*.pt"):
        saved.update(torch.load(shard, weights_only=True))
    key = {t: hashlib.sha1(t.encode()).hexdigest() for t in unique}
    vectors = {(False, t): saved[key[t]].tolist() for t in unique if key[t] in saved}
    todo = [t for t in unique if key[t] not in saved]
    cost = lambda t: min(len(t), MAX_SEQ_TOKENS * 4)  # characters that actually reach the model
    total, done_cost = sum(map(cost, todo)), 0
    start, last_report = time.perf_counter(), 0.0
    print(f"{len(data)} questions, {len(unique)} unique sessions, {len(todo)} still to embed", flush=True)
    i = 0
    while i < len(todo):
        n = 1
        while i + n < len(todo) and n < 32 and (n + 1) * (cost(todo[i + n]) // 3 + 1) <= BATCH_TOKENS:
            n += 1
        # group several batches per shard
        chunk, provider.batch_size = todo[i:i + n], n
        try:
            batch = await provider.embed(chunk, purpose="index_summary")
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            chunk, provider.batch_size = chunk[:1], 1
            batch = await provider.embed(chunk, purpose="index_summary")
        vectors.update({(False, t): v for t, v in zip(chunk, batch.vectors)})
        torch.save({key[t]: torch.tensor(v) for t, v in zip(chunk, batch.vectors)}, cache_dir / f"{key[chunk[0]]}.pt")
        i += len(chunk)
        done_cost += sum(map(cost, chunk))
        elapsed = time.perf_counter() - start
        if elapsed - last_report >= 60 or i == len(todo):
            last_report = elapsed
            left = elapsed * (total - done_cost) / max(done_cost, 1)
            print(f"embedded {i}/{len(todo)} | {100 * done_cost / total:.0f}% of text | "
                  f"{elapsed / 60:.0f} min elapsed, about {left / 60:.0f} min left", flush=True)
    queries = [x["question"] for x in data]
    plain = HuggingFaceEmbeddings(model_path, query_prefix="", model=provider._model, batch_size=16)
    variants = {}
    for name, p in (("embedding", provider), ("embedding_no_query_prefix", plain)):
        qv = (await p.embed(queries, purpose="search_query")).vectors
        variants[name] = {**{k: v for k, v in vectors.items()}, **{(True, q): v for q, v in zip(queries, qv)}}
    embed_seconds = time.perf_counter() - start
    peak = round(torch.cuda.max_memory_allocated() / 2**20) if torch.cuda.is_available() else None

    results = defaultdict(list)
    per_q = []
    for x, docs in zip(data, docs_per_q):
        gold = set(x["answer_session_ids"]) & set(docs)
        runs = {"lexical": await ranked_by_index(DualEpisodeIndex(), x["question"], docs),
                "bm25": bm25(x["question"], docs)}
        for name, vec in variants.items():
            runs[name] = await ranked_by_index(DualEpisodeIndex(Cached(vec)), x["question"], docs)
        row = {"question_id": x["question_id"], "type": x["question_type"]}
        for name, ranked in runs.items():
            row[name] = metrics(ranked, gold)
            results[name].append(row[name])
        per_q.append(row)

    report = {
        "label": "LongMemEval-S cleaned, session-level retrieval only, own scorer (not official)",
        "dataset_sha256": hashlib.sha256(Path(data_path).read_bytes()).hexdigest(),
        "questions": len(data), "sampled": bool(limit), "abstention_questions_skipped": True,
        "indexed_text": "user turns only", "max_seq_tokens": MAX_SEQ_TOKENS,
        "resumed_from_cache": len(unique) - len(todo), "dtype": "float32",
        "model": Path(model_path).name, "peak_gpu_memory_mb": peak, "embedding_seconds": round(embed_seconds),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "overall": {n: mean(r) for n, r in results.items()},
        "by_type": {t: {n: mean([q[n] for q in per_q if q["type"] == t]) for n in results}
                    for t in sorted({q["type"] for q in per_q})},
    }
    # paired bootstrap 95% CI: embedding minus BM25
    rng = random.Random(7)
    report["embedding_minus_bm25_ci95"] = {}
    for m in ("recall_any@1", "recall_all@5", "mrr"):
        d = [q["embedding"][m] - q["bm25"][m] for q in per_q]
        boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(5000))
        report["embedding_minus_bm25_ci95"][m] = [round(sum(d) / len(d), 4), round(boot[125], 4), round(boot[4875], 4)]
    suffix = f"-sample{limit}" if limit else ""
    dest = ROOT / "reports" / "benchmarks" / f"longmemeval-s-retrieval{suffix}.json"
    dest.write_text(json.dumps({**report, "per_question": per_q}, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 0)))
