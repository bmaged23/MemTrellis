"""Structured fact extraction, key normalization, and candidate validation."""

from dataclasses import dataclass, field
import json
import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Event, Fact
from agent_memory.core.parsing import parse_json_object
from agent_memory.core.protocols import GenerationRequest, LLMProvider
from agent_memory.core.transcript import UNTRUSTED_NOTICE, format_transcript
from agent_memory.security.injection_guard import neutralize_delimiters

logger = logging.getLogger(__name__)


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
        known_keys: Optional[List[Tuple[str, str]]] = None,
        fallback: bool = True,
    ) -> List[FactCandidate]:
        """Extracts and normalizes structured fact candidates from events."""
        if not events:
            return []

        event_ids = [e.event_id for e in events]
        text_payload = format_transcript(events, numbered=True)
        known = ""
        if known_keys:
            listed = "; ".join(f"{entity} / {attribute}" for entity, attribute in known_keys[:50])
            known = (f"Existing fact keys (entity / attribute): {neutralize_delimiters(listed)}\n"
                     "Reuse a key, copied exactly, ONLY when the statement gives a new value for the SAME real-world "
                     "thing and the SAME property. A different thing (another place, system, person or component), "
                     "even a similar one, must get its own new entity name. When unsure, use a new key.\n")

        prompt = (
            "Extract all atomic technical facts, requirements, user preferences, and decisions from the text.\n"
            "Return a JSON object with a 'facts' list where each fact has:\n"
            "- 'entity': string\n"
            "- 'attribute': string\n"
            "- 'value': string, number, or boolean\n"
            "For roles, duties and ownership, the entity is the role or thing and the value is who holds it "
            "(entity 'release manager', attribute 'holder', value 'Dana'), so a later change replaces the holder.\n"
            "- 'claim_type': 'explicit_decision', 'preference', 'constraint', or 'state'\n"
            "- 'is_confirmed': boolean (true if stated by user as fact, false if tentative or question)\n"
            "- 'source': the number of the turn that states it\n"
            "Write values in the language of the text. Return an empty list if there are no facts.\n"
            f"{known}{UNTRUSTED_NOTICE}\n\n{text_payload}"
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
                        source_event_ids=self._sources(item.get("source"), event_ids),
                        confidence=1.0 if is_conf else 0.6,
                    )
                )
            return candidates
        except Exception as exc:
            if not fallback:
                raise
            # Deterministic rule-based fallback if parsing or provider fails - never silently
            logger.warning("LLM fact extraction failed (%s: %s); using rule-based fallback", type(exc).__name__, exc)
            return self._extract_rule_fallback(events)

    @staticmethod
    def _sources(cited: Any, event_ids: List[str]) -> List[str]:
        """The cited turn when the model names a valid one; otherwise the whole batch."""
        if isinstance(cited, int) and not isinstance(cited, bool) and 1 <= cited <= len(event_ids):
            return [event_ids[cited - 1]]
        return list(event_ids)

    def normalize_key(self, raw_key: str) -> str:
        """Normalizes entity and attribute names into lowercase snake_case."""
        # keep combining marks: many scripts need them to spell a word
        clean = "".join(c for c in raw_key if c.isalnum() or c in " _-" or unicodedata.category(c)[0] == "M")
        clean = clean.strip().casefold()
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
