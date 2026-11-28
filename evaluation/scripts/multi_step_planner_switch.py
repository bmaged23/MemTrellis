#!/usr/bin/env python3
"""LIVE: does the planner switch multi-step retrieval on for the right questions?

Usage:  GROQ_API_KEY=... python evaluation/scripts/multi_step_planner_switch.py <Conflict_Resolution.parquet>
            <longmemeval_s_cleaned.json> <embedding model> [planner model]

For each sampled question: retrieval is run with 0 and with 1 extra step (library code, no model), and the
planner (detect_links) says whether the question needs linked facts. "auto" = the 1-step result when it says yes,
else the 0-step result. Samples: multi-hop and one-hop MemoryAgentBench (answer text in top 20) and held-out
LongMemEval (all evidence in top 10). Resumable.
"""

import asyncio
import json
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation" / "scripts"))

import answer_accuracy  # noqa: E402
import evidence_selection  # noqa: E402
from linked_facts_benchmark import matches, parse_facts  # noqa: E402
from multi_step_library_check import CachedMessages  # noqa: E402

from agent_memory.core.models import Event  # noqa: E402
from agent_memory.indexing.summary_index import DualEpisodeIndex  # noqa: E402
from agent_memory.integrations import openai_compat  # noqa: E402
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings  # noqa: E402
from agent_memory.retrieval.planner import LINKED_INSTRUCTION, RetrievalPlanner  # noqa: E402
from agent_memory.stm.retrieval_router import STMRetrievalRouter  # noqa: E402

GROUPS = {"multi_hop": 120, "conversation": 120, "one_hop": 40}


def tracking_transport(failures: list):
    """Remembers requests that never got an answer, to tell an unavailable model from an unusable reply."""
    def send(url, headers, body):
        try:
            return answer_accuracy.patient_transport(url, headers, body)
        except Exception as exc:
            failures.append(exc)
            raise

    return send


async def retrieval(parquet, dataset, model_path):
    """Hit (0 or 1) with and without the extra step for every sampled question."""
    import pyarrow.parquet as pq
    import torch

    model = HuggingFaceEmbeddings(model_path, batch_size=16)
    items = []
    contexts = pq.read_table(parquet).to_pylist()
    for group, tag in (("multi_hop", "_mh_"), ("one_hop", "_sh_")):
        rows = [r for r in contexts if tag in r["metadata"]["source"]]
        for row in rows:
            source = row["metadata"]["source"]
            events = [Event(f"{source}:{n}", "t", "u", source, i, "user", "now", content=text)
                      for i, (n, text) in enumerate(parse_facts(row["context"]))]
            index = DualEpisodeIndex(model)
            chosen = random.Random(31).sample(range(1, len(row["questions"]), 2), GROUPS[group] // len(rows))
            for qi in chosen:
                hits = []
                for steps in (0, 1):
                    top = await index.rank_events("t", row["questions"][qi], events, 20, steps=steps)
                    hits.append(int(matches(" \n ".join(e.content for e in top), row["answers"][qi])))
                items.append({"id": f"{source}:{qi}", "group": group, "question": row["questions"][qi], "hit": hits})
            print(f"retrieval {source[-6:]} done", flush=True)

    data = json.loads(Path(dataset).read_text())
    used = {x["question_id"] for x in answer_accuracy.sample(data, 50)}
    fresh = [x for x in data if x["question_id"] not in used and not x["question_id"].endswith("_abs")
             and any(m.get("has_answer") for s in x["haystack_sessions"] for m in s)]
    random.Random(23).shuffle(fresh)
    held_out = random.Random(31).sample(fresh[evidence_selection.DEV_SIZE:], GROUPS["conversation"])
    folder = Path(dataset).parent
    sessions, messages = {}, {}
    for shard in (folder / answer_accuracy.CACHE_TAG).glob("*.pt"):
        sessions.update(torch.load(shard, weights_only=True))
    for shard in (folder / f"message-vectors-{Path(model_path).name}-{evidence_selection.MAX_TOKENS}").glob("*.pt"):
        messages.update(torch.load(shard, weights_only=True))
    model._model.max_seq_length = evidence_selection.MAX_TOKENS
    provider = CachedMessages(model, messages)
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
        hits = []
        for steps in (0, 1):
            top = await index.rank_events("t", x["question"], events, 10, user_bonus=0.05, steps=steps)
            hits.append(int(gold <= {e.event_id for e in top}))
        items.append({"id": x["question_id"], "group": "conversation", "type": x["question_type"],
                      "question": x["question"], "hit": hits})
    print("retrieval conversation done", flush=True)
    return items


async def main(parquet, dataset, model_path, planner_model="qwen/qwen3.8-27b", limit=0):
    # retrieval is deterministic and slow: keep it, so that switching planner model does not repeat it
    saved = Path(dataset).parent.parent / f"switch-retrieval-{Path(model_path).name}.json"
    if saved.exists():
        items = json.loads(saved.read_text())
    else:
        items = await retrieval(parquet, dataset, model_path)
        saved.write_text(json.dumps(items))
    budget = openai_compat.BudgetTriplet(max_requests=400, max_tokens=195_000, max_estimated_spend_usd=3.0)
    failures: list = []
    llm = openai_compat.OpenAICompatibleLLM("https://api.groq.com/openai/v1", planner_model,
                                            os.environ["GROQ_API_KEY"], budget, enabled=True,
                                            transport=tracking_transport(failures))
    planner = RetrievalPlanner(STMRetrievalRouter(), llm, mode="llm", detect_links=True)
    folder = Path(dataset).parent.parent
    progress = folder / f"switch-{planner_model.replace('/', '-')}.jsonl"
    done = {}
    if progress.exists():
        done = {r["id"]: r for r in map(json.loads, progress.read_text().splitlines())}
    # interleave groups in proportion, so a stopped run stays balanced
    queues = {g: [i for i in items if i["group"] == g] for g in GROUPS}
    order = sorted((n / len(queue), g, n) for g, queue in queues.items() for n in range(len(queue)))
    stopped = None
    if int(limit):
        order = order[: int(limit)]  # groups are interleaved, so a prefix keeps their proportions
    for count, (_, group, position) in enumerate(order, 1):
        item = queues[group][position]
        if item["id"] in done:
            continue
        asks = planner._needs_model(planner.plan_with_rules(item["question"]))
        before = len(failures)
        try:
            plan = await planner.plan(item["question"])
        except openai_compat.BudgetExceeded as exc:
            plan, failures = None, failures + [exc]
        if len(failures) > before or plan is None:  # no answer at all: stop and resume later
            stopped = f"planner unavailable: {failures[-1]}"
            print("STOPPED:", stopped, flush=True)
            break
        # an unreadable reply falls back to the rules, exactly as in the engine (linked stays False)
        unusable = asks and plan.decided_by != "llm"
        linked = plan.linked
        done[item["id"]] = {"id": item["id"], "linked": linked, "decided_by": plan.decided_by,
                            "unusable_reply": unusable}
        with progress.open("a") as fh:
            fh.write(json.dumps(done[item["id"]]) + "\n")
        if count % 40 == 0:
            print(f"planned {count}/{len(order)} | tokens {budget.tokens}", flush=True)

    rng = random.Random(7)
    results = {}
    for group in GROUPS:
        rows = [{**i, **done[i["id"]]} for i in queues[group] if i["id"] in done]
        if not rows:
            continue
        values = {"never": [r["hit"][0] for r in rows], "always": [r["hit"][1] for r in rows],
                  "auto": [r["hit"][int(r["linked"])] for r in rows]}
        entry = {"n": len(rows), "switched_on": sum(r["linked"] for r in rows),
                 **{k: round(sum(v) / len(v), 4) for k, v in values.items()}}
        d = [a - b for a, b in zip(values["auto"], values["never"])]
        boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(5000))
        entry["unusable_replies"] = sum(r.get("unusable_reply", False) for r in rows)
        entry["auto_minus_never_ci95"] = [round(sum(d) / len(d), 4), round(boot[125], 4), round(boot[4875], 4)]
        results[group] = entry
    report = {"label": "LIVE planner switch for multi-step retrieval, own measures",
              "timestamp": datetime.now(timezone.utc).isoformat(), "planner_model": planner_model,
              "question_limit": int(limit),
              "instruction": LINKED_INSTRUCTION, "stopped": stopped, "tokens_this_run": budget.tokens,
              "results": results,
              "per_question": [{**{k: v for k, v in i.items() if k != "question"}, **done[i["id"]]}
                               for i in items if i["id"] in done]}
    dest = ROOT / "evaluation" / "results" / "linked-facts" / "multi-step-planner-switch.json"
    dest.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k not in ("per_question", "instruction")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*sys.argv[1:6])))
