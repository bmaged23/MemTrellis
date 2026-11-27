"""Tolerant parsing of language-model replies."""

import json
import re
from typing import Any, Dict


def parse_json_object(text: str, required_key: str = "facts") -> Dict[str, Any]:
    """
    Returns the first JSON object in a model reply that has `required_key`. Real models often wrap it in a
    Markdown code fence, prose, or a <think> block, so everything around the object is ignored.
    """
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and required_key in obj:
            return obj
    raise ValueError(f"model reply contains no JSON object with a '{required_key}' key")
