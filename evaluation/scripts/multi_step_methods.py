#!/usr/bin/env python3
"""Which multi-step retrieval method finds chained facts? (MemoryAgentBench Conflict_Resolution, no LLM.)

Usage:  python evaluation/scripts/multi_step_methods.py <Conflict_Resolution.parquet> <embedding model>

Multi-hop questions only: even-numbered ones choose a method (DEV), odd-numbered ones confirm it (TEST).
Measure: the reference answer text appears among the K returned facts. Every method returns exactly K facts.
"""

import asyncio
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation" / "scripts"))

import numpy as np  # noqa: E402
from linked_facts_benchmark import matches, parse_facts  # noqa: E402

from agent_memory.indexing.ranking import bm25_scores  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402

KS = (10, 20, 50)


def order(scores):
    return np.argsort(-scores, kind="stable")


def merge(first, others, k, keep):
    """The best `keep` share of the first ranking, then the other rankings in turn, then the rest of the first."""
    chosen = dict.fromkeys(int(i) for i in first[: max(1, int(k * keep))])
    depth = 0
    while len(chosen) < k and depth < k:
        for ranking in others:
            if depth < len(ranking) and len(chosen) < k:
                chosen.setdefault(int(ranking[depth]))
        depth += 1
    for i in first:
        if len(chosen) >= k:
            break
        chosen.setdefault(int(i))
    return list(chosen)[:k]


class Context:
    def __init__(self, provider, facts, questions):
        self.provider, self.texts, self.questions = provider, [t for _, t in facts], questions
        self.matrix = self._embed(self.texts, "index_event")
        self.q = self._embed(questions, "search_query")
        self.base = [self.matrix @ v for v in self.q]
        self.cache = {}

    def _embed(self, texts, purpose):
        return np.asarray(asyncio.run(self.provider.embed(list(texts), purpose=purpose)).vectors)

    def follow_up(self, qi, seeds):
        """Scores of every fact for 'question + seed fact', one row per seed."""
        texts = [f"{self.questions[qi]} {self.texts[s]}" for s in seeds]
        missing = [t for t in texts if t not in self.cache]
        if missing:
            self.cache.update(zip(missing, self._embed(missing, "search_query")))
        return [self.matrix @ self.cache[t] for t in texts]

    def prime(self, qis, seeds):
        """Embeds all first-step follow-up queries in large batches."""
        texts = [f"{self.questions[i]} {self.texts[s]}" for i in qis for s in order(self.base[i])[:seeds]]
        missing = [t for t in dict.fromkeys(texts) if t not in self.cache]
        if missing:
            self.cache.update(zip(missing, self._embed(missing, "search_query")))


def single(ctx, qi, k):
    return merge(order(ctx.base[qi]), [], k, 1.0)


def requery(seeds, keep, hops=1):
    def run(ctx, qi, k):
        first = order(ctx.base[qi])
        rankings, frontier, seen = [], [int(i) for i in first[:seeds]], set()
        for _ in range(hops):
            seen.update(frontier)
            found = ctx.follow_up(qi, frontier)
            level = [[int(i) for i in order(s)[:k] if int(i) not in seen] for s in found]
            rankings += level
            frontier = [r[0] for r in level if r]
        return merge(first, rankings, k, keep)

    return run


def neighbours(seeds, keep):
    """Facts similar to a retrieved fact (stored vectors only, no extra model calls)."""
    def run(ctx, qi, k):
        first = order(ctx.base[qi])
        rankings = [[int(i) for i in order(ctx.matrix @ ctx.matrix[s])[1: k]] for s in first[:seeds]]
        return merge(first, rankings, k, keep)

    return run


def linked(seeds, keep):
    """Facts sharing rare words with a retrieved fact (keyword links, no extra model calls)."""
    def run(ctx, qi, k):
        first = order(ctx.base[qi])
        docs = dict(enumerate(ctx.texts))
        rankings = []
        for s in first[:seeds]:
            scores = bm25_scores(ctx.texts[s], docs)
            rankings.append(sorted((i for i in scores if i != s and scores[i] > 0), key=lambda i: -scores[i])[:k])
        return merge(first, rankings, k, keep)

    return run


METHODS = {
    "single_search": single,
    **{f"requery_s{s}_keep{keep}": requery(s, keep) for s in (3, 5, 10) for keep in (0.3, 0.5)},
    **{f"requery2hops_s{s}_keep{keep}": requery(s, keep, hops=2) for s in (3, 5) for keep in (0.3,)},
    **{f"neighbours_s{s}_keep{keep}": neighbours(s, keep) for s in (3, 5) for keep in (0.5,)},
    **{f"keywordlinks_s{s}_keep{keep}": linked(s, keep) for s in (3, 5) for keep in (0.3, 0.5)},
}


def main(data_path, model_path):
    import pyarrow.parquet as pq

    provider = HuggingFaceEmbeddings(model_path, batch_size=32)
    contexts = []
    for row in pq.read_table(data_path).to_pylist():
        if "_mh_" not in row["metadata"]["source"]:
            continue
        ctx = Context(provider, parse_facts(row["context"]), row["questions"])
        ctx.name, ctx.answers = row["metadata"]["source"], row["answers"]
        contexts.append(ctx)
        print(f"embedded {ctx.name}: {len(ctx.texts)} facts", flush=True)

    def evaluate(names, parity):
        hits = {n: {k: [] for k in KS} for n in names}
        for ctx in contexts:
            ids = range(parity, len(ctx.questions), 2)
            ctx.prime(ids, 10)
            for n in names:
                for k in KS:
                    for qi in ids:
                        top = METHODS[n](ctx, qi, k)
                        assert len(top) == min(k, len(ctx.texts))
                        hits[n][k].append(matches(" \n ".join(ctx.texts[i] for i in top), ctx.answers[qi]))
                print(f"  {ctx.name[-4:]} {n} done", flush=True)
        return hits

    def table(hits):
        return {n: {f"top{k}": round(sum(v) / len(v), 4) for k, v in per.items()} for n, per in hits.items()}

    dev = table(evaluate(list(METHODS), 0))
    best = max((n for n in dev if n != "single_search"), key=lambda n: (dev[n]["top20"], dev[n]["top50"]))
    test_hits = evaluate(["single_search", best], 1)
    rng = random.Random(7)
    intervals = {}
    for k in KS:
        d = [int(b) - int(a) for a, b in zip(test_hits["single_search"][k], test_hits[best][k])]
        boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(5000))
        intervals[f"top{k}"] = [round(sum(d) / len(d), 4), round(boot[125], 4), round(boot[4875], 4)]
    report = {"label": "MemoryAgentBench multi-hop retrieval, own measure (answer text among returned facts)",
              "timestamp": datetime.now(timezone.utc).isoformat(), "model": Path(model_path).name,
              "dev_questions": len(test_hits["single_search"][10]), "dev": dev, "chosen_on_dev": best,
              "test": table(test_hits), "test_difference_ci95": intervals}
    dest = ROOT / "evaluation" / "results" / "linked-facts" / "multi-step-method-selection.json"
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
