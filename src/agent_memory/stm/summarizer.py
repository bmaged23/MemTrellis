"""Episode summarization and source evidence anchoring."""

from dataclasses import dataclass, field
import json
from typing import Any, Dict, List, Optional

from agent_memory.core.models import Episode, Event
from agent_memory.core.protocols import GenerationRequest, LLMProvider


@dataclass
class StructuredSummary:
    """Structured synthesis of conversation events with explicit decision and evidence grounding."""
    topic: str
    decisions: List[str]
    rationale: List[str]
    unresolved_work: List[str]
    anchored_event_ids: List[str]
    summary_text: str


class EpisodeSummarizer:
    """Generates faithful, source-grounded summaries from event sequences."""

    def __init__(self, llm_provider: LLMProvider) -> None:
        self.llm_provider = llm_provider

    async def summarize_events(self, topic: str, events: List[Event]) -> StructuredSummary:
        """Produces a structured summary with decisions, rationale, and source anchors."""
        if not events:
            return StructuredSummary(
                topic=topic,
                decisions=[],
                rationale=[],
                unresolved_work=[],
                anchored_event_ids=[],
                summary_text="Empty episode.",
            )

        event_ids = [e.event_id for e in events]
        lines = [f"[{e.role.upper()}]: {e.content or ''}" for e in events]
        formatted_history = "\n".join(lines)

        prompt = (
            f"Topic: {topic}\n"
            f"Analyze the following conversation events and return a JSON object with keys: "
            f"'decisions' (list of strings), 'rationale' (list of strings), "
            f"'unresolved_work' (list of strings), and 'summary_text' (concise paragraph).\n\n"
            f"{formatted_history}"
        )

        request = GenerationRequest(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            response_schema={
                "type": "object",
                "properties": {
                    "decisions": {"type": "array", "items": {"type": "string"}},
                    "rationale": {"type": "array", "items": {"type": "string"}},
                    "unresolved_work": {"type": "array", "items": {"type": "string"}},
                    "summary_text": {"type": "string"},
                },
                "required": ["decisions", "rationale", "unresolved_work", "summary_text"],
            },
        )

        try:
            res = await self.llm_provider.generate(request)
            parsed = json.loads(res.content)
            return StructuredSummary(
                topic=topic,
                decisions=parsed.get("decisions", []),
                rationale=parsed.get("rationale", []),
                unresolved_work=parsed.get("unresolved_work", []),
                anchored_event_ids=event_ids,
                summary_text=parsed.get("summary_text", f"Discussion regarding {topic}."),
            )
        except Exception:
            # Deterministic offline fallback if model output is not strict JSON
            decisions = [e.content for e in events if e.role == "assistant" and e.content]
            return StructuredSummary(
                topic=topic,
                decisions=decisions[:2],
                rationale=["Extracted from source conversation turns."],
                unresolved_work=[],
                anchored_event_ids=event_ids,
                summary_text=f"Summary of {topic}: {len(events)} turns processed.",
            )
