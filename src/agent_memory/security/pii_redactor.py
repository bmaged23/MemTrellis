"""PII redactor for memory trace serialization."""

import re
from dataclasses import dataclass
from typing import Any, List, Tuple


@dataclass
class RedactionResult:
    redacted_text: str
    redaction_count: int
    categories_hit: List[str]


# Pattern registry: (category_name, compiled_regex, replacement)
_PII_PATTERNS: List[Tuple[str, re.Pattern, str]] = [
    (
        "EMAIL",
        re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", re.IGNORECASE),
        "[REDACTED:EMAIL]",
    ),
    # cards first, so their digits are not partly taken for phone numbers
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b"),
        "[REDACTED:CC]",
    ),
    (
        "PHONE_US",
        re.compile(r"(?<!\w)(?:\+1[\s\-]?)?(?:\(\d{3}\)|\b\d{3})[\s\-]?\d{3}[\s\-]?\d{4}\b"),
        "[REDACTED:PHONE]",
    ),
    (
        "SSN",
        # separators required: a bare 9-digit number is usually an ID, not a social security number
        re.compile(r"\b\d{3}[-\s]\d{2}[-\s]\d{4}\b"),
        "[REDACTED:SSN]",
    ),
    (
        "IP_ADDRESS",
        re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
        "[REDACTED:IP]",
    ),
]


class PIIRedactor:
    """
    Pattern-based PII redactor for memory trace serialization.

    Applies a configurable set of regex patterns in order and replaces
    matching spans with category placeholders. Safe to call on structured
    JSON strings or plain text.
    """

    def __init__(self, extra_patterns: List[Tuple[str, str, str]] | None = None) -> None:
        """
        Args:
            extra_patterns: list of (category, regex_str, replacement) tuples
                            to append to the default pattern set.
        """
        self._patterns = list(_PII_PATTERNS)
        if extra_patterns:
            for cat, pat, repl in extra_patterns:
                self._patterns.append((cat, re.compile(pat, re.IGNORECASE), repl))

    def redact(self, text: str) -> RedactionResult:
        """
        Redacts all PII from text.

        Returns a RedactionResult with the cleaned text, total count of
        redactions made, and the category names that matched.
        """
        result = text
        total_count = 0
        categories_hit: List[str] = []

        for category, pattern, replacement in self._patterns:
            matches = pattern.findall(result)
            if matches:
                result = pattern.sub(replacement, result)
                total_count += len(matches)
                if category not in categories_hit:
                    categories_hit.append(category)

        return RedactionResult(
            redacted_text=result,
            redaction_count=total_count,
            categories_hit=categories_hit,
        )

    def redact_dict(self, data: Any) -> Any:
        """
        Recursively redacts all string values in a nested dict/list structure.
        Returns a new dict (does not mutate the original).
        """
        return self._redact_value(data)

    def _redact_value(self, value):
        if isinstance(value, str):
            return self.redact(value).redacted_text
        elif isinstance(value, dict):
            return {k: self._redact_value(v) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._redact_value(item) for item in value]
        return value
