"""Structured fact extraction, key normalization, and candidate validation."""

from dataclasses import dataclass, field
import json
import logging
import re
from typing import Any, Dict, List, Optional

from agent_memory.core.models import Event, Fact
from agent_memory.core.protocols import GenerationRequest, LLMProvider

logger = logging.getLogger(__name__)


def parse_json_object(text: str) -> Dict[str, Any]:
    """
    Parses the JSON object in a model reply. Real models often wrap it in a Markdown code fence,
    prose, or a <think> block, so everything around the first decodable object with 'facts' is ignored.
    """
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("facts"), list):
            return obj
    raise ValueError("model reply contains no JSON object with a 'facts' list")


@dataclass
class FactCandidate:
    """Extracted atomic fact candidate before reconciliation."""
    entity_id: str
    attribute: str
    value_json: Any
    claim_type: str
    assertion_status: str
    source_event_ids: List[str]
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    confidence: float = 1.0


class StructuredFactExtractor:
    """Extracts atomic Entity-Attribute-Value assertions from conversation turns."""

    def __init__(self, llm_provider: LLMProvider) -> None:
        self.llm_provider = llm_provider

    async def extract_candidates(
        self,
        tenant_id: str,
        user_id: str,
        events: List[Event],
    ) -> List[FactCandidate]:
        """Extracts and normalizes structured fact candidates from events."""
        if not events:
            return []

        event_ids = [e.event_id for e in events]
        text_payload = "\n".join([f"[{e.role.upper()}]: {e.content or ''}" for e in events])

        prompt = (
            "Extract all atomic technical facts, requirements, user preferences, and decisions from the text.\n"
            "Return a JSON object with a 'facts' list where each fact has:\n"
            "- 'entity': string\n"
            "- 'attribute': string\n"
            "- 'value': string, number, or boolean\n"
            "- 'claim_type': 'explicit_decision', 'preference', 'constraint', or 'state'\n"
            "- 'is_confirmed': boolean (true if stated by user as fact, false if tentative or question)\n\n"
            f"Input Text:\n{text_payload}"
        )

        request = GenerationRequest(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            response_schema={
                "type": "object",
                "properties": {
                    "facts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "entity": {"type": "string"},
                                "attribute": {"type": "string"},
                                "value": {},
                                "claim_type": {"type": "string"},
                                "is_confirmed": {"type": "boolean"},
                            },
                            "required": ["entity", "attribute", "value", "claim_type", "is_confirmed"],
                        },
                    }
                },
                "required": ["facts"],
            },
        )

        try:
            res = await self.llm_provider.generate(request)
            parsed = parse_json_object(res.content)
            candidates: List[FactCandidate] = []
            for item in parsed.get("facts", []):
                norm_entity = self.normalize_key(item.get("entity", ""))
                norm_attr = self.normalize_key(item.get("attribute", ""))
                if not norm_entity or not norm_attr:
                    continue

                is_conf = item.get("is_confirmed", True)
                candidates.append(
                    FactCandidate(
                        entity_id=norm_entity,
                        attribute=norm_attr,
                        value_json=item.get("value"),
                        claim_type=item.get("claim_type", "explicit_decision"),
                        assertion_status="confirmed" if is_conf else "tentative",
                        source_event_ids=event_ids,
                        confidence=1.0 if is_conf else 0.6,
                    )
                )
            return candidates
        except Exception as exc:
            # Deterministic rule-based fallback if parsing or provider fails - never silently
            logger.warning("LLM fact extraction failed (%s: %s); using rule-based fallback", type(exc).__name__, exc)
            return self._extract_rule_fallback(events)

    def normalize_key(self, raw_key: str) -> str:
        """Normalizes entity and attribute names into lowercase snake_case."""
        clean = re.sub(r"[^\w\s-]", "", raw_key).strip().lower()
        return re.sub(r"[-\s]+", "_", clean)

    def _extract_rule_fallback(self, events: List[Event]) -> List[FactCandidate]:
        """Deterministic pattern matcher for offline fallback and tests."""
        candidates: List[FactCandidate] = []
        for e in events:
            text = e.content or ""
            # Simple pattern: "use X for Y" or "X = Y"
            m = re.search(r"use\s+([\w\s+]+)\s+for\s+([\w\s]+)", text, re.IGNORECASE)
            if m:
                val = m.group(1).strip()
                entity = self.normalize_key(m.group(2))
                candidates.append(
                    FactCandidate(
                        entity_id=entity,
                        attribute="technology",
                        value_json=val,
                        claim_type="explicit_decision",
                        assertion_status="confirmed",
                        source_event_ids=[e.event_id],
                        confidence=1.0,
                    )
                )
        return candidates


def evaluate_extraction_metrics(
    predicted: List[FactCandidate],
    gold: List[FactCandidate],
) -> Dict[str, float]:
    """Calculates Precision, Recall, and F1 over extracted fact candidates."""
    if not predicted and not gold:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0}
    if not predicted or not gold:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    pred_keys = {(p.entity_id, p.attribute, str(p.value_json)) for p in predicted}
    gold_keys = {(g.entity_id, g.attribute, str(g.value_json)) for g in gold}

    tp = len(pred_keys.intersection(gold_keys))
    fp = len(pred_keys - gold_keys)
    fn = len(gold_keys - pred_keys)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0

    return {"precision": precision, "recall": recall, "f1": f1}
