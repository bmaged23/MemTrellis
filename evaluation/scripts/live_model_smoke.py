#!/usr/bin/env python3
"""LIVE LLM smoke test over an OpenAI-compatible API (opt-in, budget-capped, never part of CI).

Usage:  GROQ_API_KEY=... python evaluation/scripts/live_model_smoke.py groq openai/gpt-oss-20b
        OLLAMA_API_KEY=... python evaluation/scripts/live_model_smoke.py ollama gpt-oss:20b
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.core.models import Event  # noqa: E402
from agent_memory.core.protocols import GenerationRequest  # noqa: E402
from agent_memory.integrations.openai_compat import BudgetTriplet, OpenAICompatibleLLM  # noqa: E402
from agent_memory.stm.fact_extractor import StructuredFactExtractor, parse_json_object  # noqa: E402

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "ollama": ("https://ollama.com/v1", "OLLAMA_API_KEY"),
}

# (name, user text, {expected value substring: expected assertion status})
CASES = [
    ("decision", "We decided to use PostgreSQL for the billing database.", {"postgres": "confirmed"}),
    ("two-facts", "The API listens on port 8443 and we deploy to eu-west-1.",
     {"8443": "confirmed", "eu-west-1": "confirmed"}),
    ("tentative", "Maybe we could switch the cache to Redis someday, not sure yet.", {"redis": "tentative"}),
]


class Recording:
    """Wraps the provider so a silent extractor fallback can be detected."""

    def __init__(self, inner):
        self.inner, self.calls = inner, []

    async def capabilities(self):
        return await self.inner.capabilities()

    async def generate(self, request):
        rec = {"content": None, "error": None}
        self.calls.append(rec)
        start = time.perf_counter()
        try:
            res = await self.inner.generate(request)
            rec.update(content=res.content, prompt_tokens=res.prompt_tokens, completion_tokens=res.completion_tokens)
            return res
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            rec["seconds"] = round(time.perf_counter() - start, 2)


async def run(provider: str, model: str) -> int:
    base_url, key_var = PROVIDERS[provider]
    key = os.environ.get(key_var)
    if not key:
        print(f"{key_var} is not set")
        return 2
    budget = BudgetTriplet(max_requests=10, max_tokens=20_000, max_estimated_spend_usd=1.0)
    llm = Recording(OpenAICompatibleLLM(base_url, model, key, budget, enabled=True))
    results = []

    try:
        ping = await llm.generate(GenerationRequest(messages=[{"role": "user", "content": "Reply with the word OK."}]))
        results.append({"case": "ping", "passed": "ok" in (ping.content or "").lower()})
    except Exception:
        results.append({"case": "ping", "passed": False})

    if results[0]["passed"]:
        extractor = StructuredFactExtractor(llm)
        for name, text, expected in CASES:
            event = Event(event_id=f"evt_{name}", tenant_id="t", user_id="u", conversation_id="c", ordinal=0,
                          role="user", content=text, created_at=datetime.now(timezone.utc).isoformat())
            facts = await extractor.extract_candidates("t", "u", [event])
            raw = llm.calls[-1]
            try:
                parse_json_object(raw["content"])
                fallback = False
            except Exception:
                fallback = True
            found = {v: next((f.assertion_status for f in facts if v in str(f.value_json).lower()), None)
                     for v in expected}
            results.append({"case": name, "fallback_used": fallback, "expected": expected, "found": found,
                            "passed": not fallback and found == expected,
                            "facts": [[f.entity_id, f.attribute, f.value_json, f.assertion_status] for f in facts]})

    report = {"label": "LIVE", "model": model, "endpoint": base_url,
              "timestamp": datetime.now(timezone.utc).isoformat(),
              "requests": budget.requests, "total_tokens": budget.tokens,
              "results": results, "calls": llm.calls}
    text = json.dumps(report, indent=2, default=str).replace(key, "<redacted>")
    dest = ROOT / "evaluation" / "results" / "live-smoke" / f"{provider}-{model.split('/')[-1].replace(':', '-')}.json"
    dest.write_text(text)
    for r in results:
        print(r["case"], "PASS" if r["passed"] else "FAIL",
              "" if r["case"] == "ping" else f"fallback={r['fallback_used']} found={r['found']}")
    for c in llm.calls:
        print("  call:", c["seconds"], "s", c.get("prompt_tokens"), "+", c.get("completion_tokens"), "tok",
              c["error"] or repr((c["content"] or "")[:160]))
    print("requests", budget.requests, "tokens", budget.tokens, "->", dest)
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    args = sys.argv[1:] or ["groq", "openai/gpt-oss-20b"]
    raise SystemExit(asyncio.run(run(args[0], args[1])))
