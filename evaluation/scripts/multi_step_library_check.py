#!/usr/bin/env python3
"""Checks the LIBRARY's multi-step retrieval (DualEpisodeIndex.rank_events) on two datasets.

Usage:  python evaluation/scripts/multi_step_library_check.py <Conflict_Resolution.parquet>
            <longmemeval_s_cleaned.json> <model>

1. MemoryAgentBench multi-hop TEST questions (answer text among 20 facts).
2. LongMemEval held-out questions of evidence_selection.py: all evidence messages among 10 selected from the top 5
   sessions, with the default user bonus - to see whether extra steps hurt ordinary conversation retrieval.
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
sys.path.insert(0, str(ROOT / "evaluation" / "scripts"))

import answer_accuracy  # noqa: E402
import evidence_selection  # noqa: E402
from linked_facts_benchmark import matches, parse_facts  # noqa: E402

from agent_memory.core.models import Event  # noqa: E402
from agent_memory.core.protocols import EmbeddingBatch  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402

STEPS = (0, 1, 2)


class CachedMessages:
    """Real model for queries and unseen texts; stored vectors for LongMemEval messages."""

    def __init__(self, model, saved):
        self.model, self.saved = model, saved

    async def metadata(self):
        return await self.model.metadata()

    async def embed(self, texts, *, purpose=""):
        if purpose != "search_query" and all(evidence_selection.digest(t) in self.saved for t in texts):
            vectors = [self.saved[evidence_selection.digest(t)].tolist() for t in texts]
            return EmbeddingBatch(vectors, "cached", len(vectors[0]))
        return await self.model.embed(texts, purpose=purpose)


def summarize(rows):
    base = rows[0]
    rng = random.Random(7)
    out = {}
    for steps, values in rows.items():
        entry = {"share": round(sum(values) / len(values), 4), "n": len(values)}
        if steps:
            d = [int(b) - int(a) for a, b in zip(base, values)]
            boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(5000))
            entry["minus_single_ci95"] = [round(sum(d) / len(d), 4), round(boot[125], 4), round(boot[4875], 4)]
        out[f"steps{steps}"] = entry
    return out


async def main(parquet, dataset, model_path):
    import pyarrow.parquet as pq
    import torch

    model = HuggingFaceEmbeddings(model_path, batch_size=16)
    chains = {s: [] for s in STEPS}
    seconds = {s: 0.0 for s in STEPS}
    for row in pq.read_table(parquet).to_pylist():
        source = row["metadata"]["source"]
        if "_mh_" not in source:
            continue
        events = [Event(f"{source}:{n}", "t", "u", source, i, "user", "now", content=text)
                  for i, (n, text) in enumerate(parse_facts(row["context"]))]
        index = DualEpisodeIndex(model)
        await index.rank_events("t", "warm up", events, 1)
        for qi in range(1, len(row["questions"]), 2):
            for steps in STEPS:
                start = time.perf_counter()
                top = await index.rank_events("t", row["questions"][qi], events, 20, steps=steps)
                seconds[steps] += time.perf_counter() - start
                chains[steps].append(matches(" \n ".join(e.content for e in top), row["answers"][qi]))
                index._queries.clear()  # time each variant without help from the previous one
        print(f"chains {source[-4:]} done", flush=True)

    data = json.loads(Path(dataset).read_text())
    used = {x["question_id"] for x in answer_accuracy.sample(data, 50)}
    fresh = [x for x in data if x["question_id"] not in used and not x["question_id"].endswith("_abs")
             and any(m.get("has_answer") for s in x["haystack_sessions"] for m in s)]
    random.Random(23).shuffle(fresh)
    held_out = fresh[evidence_selection.DEV_SIZE:]
    folder = Path(dataset).parent
    sessions, messages = {}, {}
    for shard in (folder / answer_accuracy.CACHE_TAG).glob("*.pt"):
        sessions.update(torch.load(shard, weights_only=True))
    for shard in (folder / f"message-vectors-{Path(model_path).name}-{evidence_selection.MAX_TOKENS}").glob("*.pt"):
        messages.update(torch.load(shard, weights_only=True))
    model._model.max_seq_length = evidence_selection.MAX_TOKENS
    provider = CachedMessages(model, messages)
    conversations = {s: [] for s in STEPS}
    for x in held_out:
        q = torch.tensor((await model.embed([x["question"]], purpose="search_query")).vectors[0])
        scored = sorted(
            ((float(q @ sessions[evidence_selection.digest("\n".join(m["content"] for m in t if m["role"] == "user"))]),
              sid, t) for sid, t in zip(x["haystack_session_ids"], x["haystack_sessions"])), key=lambda s: -s[0])[:5]
        dates = dict(zip(x["haystack_session_ids"], x["haystack_dates"]))
        events = [Event(f"{sid}|{i}", "t", "u", sid, i, m["role"], dates[sid], content=m["content"])
                  for _, sid, turns in sorted(scored, key=lambda s: dates[s[1]])
                  for i, m in enumerate(turns) if m["content"]]
        gold = {f"{sid}|{i}" for sid, turns in zip(x["haystack_session_ids"], x["haystack_sessions"])
                for i, m in enumerate(turns) if m.get("has_answer")}
        index = DualEpisodeIndex(provider)
        for steps in STEPS:
            top = await index.rank_events("t", x["question"], events, 10, user_bonus=0.05, steps=steps)
            conversations[steps].append(gold <= {e.event_id for e in top})
    report = {
        "label": "Library multi-step retrieval check, own measures", "model": Path(model_path).name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "multi_hop_facts_top20": summarize(chains),
        "multi_hop_seconds_per_query": {f"steps{s}": round(seconds[s] / len(chains[s]), 3) for s in STEPS},
        "conversation_evidence_top10": summarize(conversations),
    }
    dest = ROOT / "evaluation" / "results" / "linked-facts" / "multi-step-library-check.json"
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*sys.argv[1:4])))
