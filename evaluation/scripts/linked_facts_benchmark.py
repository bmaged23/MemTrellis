#!/usr/bin/env python3
"""MemoryAgentBench "Conflict_Resolution": can retrieval surface the newest facts so a model answers correctly?

Usage:  GROQ_API_KEY=... python evaluation/scripts/linked_facts_benchmark.py <Conflict_Resolution.parquet>
            <embedding model>
                                                                  [questions per context] [answer model]

Each numbered fact is stored as one message (no automatic fact extraction). Messages are ranked with
DualEpisodeIndex.rank_events and the top K are given to the answering model. Scoring is normalized substring
match against the reference answers. OUR OWN SETUP, not an official MemoryAgentBench score.
"""

import asyncio
import json
import os
import random
import re
import string
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation" / "scripts"))

from answer_accuracy import Quota, patient_transport  # noqa: E402

from agent_memory.core.models import Event  # noqa: E402
from agent_memory.core.protocols import GenerationRequest  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations import openai_compat  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402

TOP_K = 20
RECALL_KS = (10, 20, 50)
PROMPT = (
    "Answer the question using only the numbered facts below, even where they differ from what you know. Facts "
    "with a larger serial number are newer and replace older facts about the same thing. The question may need "
    "several facts chained together. Reply with the answer only, as short as possible. If the facts are not "
    "enough, reply: unknown."
)


def normalize(text: str) -> str:
    text = "".join(c for c in str(text).lower() if c not in string.punctuation)
    return " ".join(w for w in text.split() if w not in ("a", "an", "the"))


def matches(prediction: str, references: list) -> bool:
    answer = f" {normalize(prediction)} "
    return any(normalize(r) and f" {normalize(r)} " in answer for r in references)


def parse_facts(context: str) -> list:
    return [(int(m.group(1)), m.group(2).strip()) for m in re.finditer(r"(?m)^(\d+)\.\s+(.+)$", context)]


async def main(data_path: str, model_path: str, per_context: int = 25, answer_model: str = "qwen/qwen3.8-27b"):
    import pyarrow.parquet as pq

    contexts = pq.read_table(data_path).to_pylist()
    embedder = HuggingFaceEmbeddings(model_path, batch_size=32)
    budget = openai_compat.BudgetTriplet(max_requests=900, max_tokens=190_000, max_estimated_spend_usd=5.0)
    llm = openai_compat.OpenAICompatibleLLM("https://api.groq.com/openai/v1", answer_model,
                                            os.environ["GROQ_API_KEY"], budget, enabled=True,
                                            transport=patient_transport)
    progress = Path(data_path).parent.parent / f"conflict-{answer_model.replace('/', '-')}-k{TOP_K}.jsonl"
    done = {}
    if progress.exists():
        done = {r["id"]: r for r in map(json.loads, progress.read_text().splitlines())}

    prepared, recall = [], defaultdict(lambda: defaultdict(list))
    for row in contexts:
        source = row["metadata"]["source"]
        facts = parse_facts(row["context"])
        events = [Event(f"{source}:{n}", "t", "u", source, i, "user", "", content=text, metadata={"serial": n})
                  for i, (n, text) in enumerate(facts)]
        index = DualEpisodeIndex(embedder)
        ranked = []
        for question in row["questions"]:  # every question: the retrieval measure costs no tokens
            ranked.append(await index.rank_events("t", question, events, max(RECALL_KS)))
        for question, top, answers in zip(row["questions"], ranked, row["answers"]):
            for k in RECALL_KS:
                text = " \n ".join(e.content for e in top[:k])
                recall[source][k].append(matches(text, answers))
        chosen = random.Random(5).sample(range(len(row["questions"])), min(per_context, len(row["questions"])))
        prepared.append((source, len(facts), [(i, row["questions"][i], row["answers"][i], ranked[i][:TOP_K])
                                              for i in chosen]))
        print(f"{source}: {len(facts)} facts indexed; answer text in top {TOP_K}: "
              f"{sum(recall[source][TOP_K])}/{len(row['questions'])}", flush=True)

    stopped = None
    for position in range(per_context):  # one question per context in turn, so a stopped run stays balanced
        for source, _, items in prepared:
            if stopped or position >= len(items):
                continue
            number, question, answers, top = items[position]
            key = f"{source}:{number}"
            if key in done:
                continue
            listed = "\n".join(f"{e.metadata['serial']}. {e.content}"
                               for e in sorted(top, key=lambda e: e.metadata["serial"]))
            try:
                result = await llm.generate(GenerationRequest(
                    messages=[{"role": "user", "content": f"{PROMPT}\n\n{listed}\n\nQuestion: {question}"}],
                    temperature=0.0, max_tokens=600))
            except (Quota, openai_compat.BudgetExceeded) as exc:
                stopped = str(exc)
                print("STOPPED:", stopped, flush=True)
                continue
            answer = (result.content or "").split("</think>")[-1].strip()
            record = {"id": key, "source": source, "correct": matches(answer, answers), "answer": answer[:200],
                      "reference": answers[:3], "answer_text_retrieved":
                          matches(" \n ".join(e.content for e in top), answers)}
            done[key] = record
            with progress.open("a") as fh:
                fh.write(json.dumps(record) + "\n")
        if position % 5 == 4:
            print(f"answered {len(done)} | tokens {budget.tokens}", flush=True)

    def share(values):
        return {"n": len(values), "share": round(sum(values) / len(values), 3)} if values else {"n": 0}

    rows = list(done.values())
    groups = {"single_hop": [r for r in rows if "_sh_" in r["source"]],
              "multi_hop": [r for r in rows if "_mh_" in r["source"]]}
    report = {
        "label": "MemoryAgentBench Conflict_Resolution, own setup and scorer - not an official score",
        "timestamp": datetime.now(timezone.utc).isoformat(), "answer_model": answer_model, "top_k": TOP_K,
        "embedding_model": Path(model_path).name, "prompt": PROMPT, "stopped": stopped,
        "tokens_this_run": budget.tokens, "overall": share([r["correct"] for r in rows]),
        "by_group": {g: {"accuracy": share([r["correct"] for r in v]),
                         "accuracy_when_answer_text_retrieved":
                             share([r["correct"] for r in v if r["answer_text_retrieved"]])}
                     for g, v in groups.items()},
        "by_context": {s: {"facts": n, "accuracy": share([r["correct"] for r in rows if r["source"] == s]),
                           "answer_text_retrieved_all_questions": {f"top{k}": share(recall[s][k]) for k in RECALL_KS}}
                       for s, n, _ in prepared},
    }
    dest = ROOT / "evaluation" / "results" / "linked-facts" / "memoryagentbench-conflicts.json"
    dest.write_text(json.dumps({**report, "per_question": rows}, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "prompt"}, indent=1))
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    sys.exit(asyncio.run(main(a[0], a[1], int(a[2]) if len(a) > 2 else 25, *a[3:4])))
