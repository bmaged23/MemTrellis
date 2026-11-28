#!/usr/bin/env python3
"""Compares lexical vs embedding episode retrieval through the real DualEpisodeIndex code path.

Usage (inside an environment with the [hf] extra):
    python evaluation/scripts/compare_search_methods.py <model path or HF id>
"""

import asyncio
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.core.models import Episode  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402

DATA = ROOT / "evaluation" / "datasets" / "paraphrase_retrieval_set.json"


async def evaluate(index: DualEpisodeIndex, data: dict) -> list:
    for did, text in data["documents"].items():
        await index.index_episode(Episode(episode_id=did, tenant_id="t", user_id="u", conversation_id="c",
                                          topic=did, status="closed", source_spans=[], summary_text=text,
                                          created_at="2026-11-27T00:00:00+00:00"))
    rows = []
    for item in data["queries"]:
        start = time.perf_counter()
        hits = await index.search_episodes("t", item["query"], k=len(data["documents"]))
        ms = (time.perf_counter() - start) * 1000
        ids = [e.episode_id for e, _ in hits]
        rank = ids.index(item["gold"]) + 1 if item["gold"] else None
        # a lexical tie at the top is not a real hit: rank the gold last among equal scores
        if item["gold"]:
            gold_score = dict((e.episode_id, s) for e, s in hits)[item["gold"]]
            rank = sum(1 for _, s in hits if s >= gold_score)
        rows.append({**item, "rank": rank, "top_score": round(hits[0][1], 4), "latency_ms": round(ms, 2),
                     "top3": ids[:3]})
    return rows


def summarize(rows: list) -> dict:
    out = {}
    for kind in ("lexical", "paraphrase", "all_answerable"):
        sel = [r for r in rows if r["gold"] and (kind == "all_answerable" or r["kind"] == kind)]
        out[kind] = {"n": len(sel),
                     "recall@1": round(sum(r["rank"] <= 1 for r in sel) / len(sel), 3),
                     "recall@3": round(sum(r["rank"] <= 3 for r in sel) / len(sel), 3),
                     "mrr": round(sum(1 / r["rank"] for r in sel) / len(sel), 3)}
    answerable = [r["top_score"] for r in rows if r["gold"]]
    unanswerable = [r["top_score"] for r in rows if not r["gold"]]
    out["abstention_scores"] = {"answerable_min": min(answerable), "unanswerable_max": max(unanswerable),
                                "unanswerable_min": min(unanswerable),
                                "unanswerable_above_0.25": sum(s >= 0.25 for s in unanswerable),
                                "n_unanswerable": len(unanswerable)}
    return out


def bootstrap_mrr_diff(a: list, b: list, n: int = 10_000, seed: int = 7) -> list:
    """Paired bootstrap 95% CI of MRR(b) - MRR(a) over answerable queries."""
    d = [1 / y["rank"] - 1 / x["rank"] for x, y in zip(a, b) if x["gold"]]
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(n))
    return [round(sum(d) / len(d), 3), round(means[int(0.025 * n)], 3), round(means[int(0.975 * n)], 3)]


async def main(model_path: str) -> int:
    import torch

    data = json.loads(DATA.read_text())
    lexical = await evaluate(DualEpisodeIndex(), data)
    t0 = time.perf_counter()
    provider = HuggingFaceEmbeddings(model_path)
    load_s = time.perf_counter() - t0
    dense = await evaluate(DualEpisodeIndex(provider), data)
    plain = await evaluate(DualEpisodeIndex(HuggingFaceEmbeddings(model_path, query_prefix="", model=provider._model)),
                           data)
    meta = await provider.metadata()
    cuda = torch.cuda.is_available()
    report = {
        "label": "LOCAL model, synthetic first-party set", "dataset": DATA.name, "note": data["description"],
        "model": Path(model_path).name, "dimension": meta.dimension,
        "device": torch.cuda.get_device_name(0) if cuda else "cpu", "torch": torch.__version__, "dtype": "float32",
        "model_load_seconds": round(load_s, 2),
        "peak_gpu_memory_mb": round(torch.cuda.max_memory_allocated() / 2**20) if cuda else None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "summary": {"lexical": summarize(lexical), "embedding": summarize(dense),
                    "embedding_no_query_prefix": summarize(plain)},
        "mrr_diff_embedding_minus_lexical_mean_lo_hi": bootstrap_mrr_diff(lexical, dense),
        "rows": {"lexical": lexical, "embedding": dense, "embedding_no_query_prefix": plain},
    }
    dest = ROOT / "evaluation" / "results" / "retrieval" / "paraphrase-set-qwen3-embedding.json"
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k not in ("rows", "note")}, indent=1))
    for r in dense:
        if r["gold"] and r["rank"] > 1:
            print("embedding miss:", r["query"], "gold", r["gold"], "rank", r["rank"], "top3", r["top3"])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "Qwen/Qwen3-Embedding-0.6B")))
