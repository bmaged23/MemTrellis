"""Configurable trigger phrases used by the rule-based routers.

The routers match plain phrases, so an application whose users write differently (another domain or
language) supplies its own lists: ``MemoryEngine(phrases=RoutingPhrases().extend(recap=("...",)))``.
Swapping the embedding model does not change these.
"""

import dataclasses
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class RoutingPhrases:
    # STM retrieval router
    greetings: Tuple[str, ...] = ("hello", "hi", "how are you", "who are you", "what is 2+2", "write a poem")
    exact: Tuple[str, ...] = ("what exactly did i say", "exact quote", "exact code", "verbatim", "exact error")
    rationale: Tuple[str, ...] = ("why did we", "reason for", "how did we decide", "what was the rationale")
    recap: Tuple[str, ...] = ("recap", "summarize", "timeline", "what did we do", "what happened")
    setting: Tuple[str, ...] = ("what is the current", "which database", "what setting", "active constraint",
                                "configuration")
    # Fact indexing router
    chitchat: Tuple[str, ...] = ("hello", "hi", "hey", "good morning", "good evening", "thanks", "thank you", "bye")
    decision: Tuple[str, ...] = ("use ", "decide", "switch to", "prefer", "require", "must ", "set ", "select",
                                 "change to", "always", "never", "constraint", "our database is")
    # Adaptive retriever: ask for raw evidence
    evidence: Tuple[str, ...] = ("quote", "verbatim", "code", "exact", "hash", "commit")

    def extend(self, **extra: Tuple[str, ...]) -> "RoutingPhrases":
        """Returns a copy with phrases appended to the named lists (matching is case-insensitive)."""
        return dataclasses.replace(
            self, **{name: getattr(self, name) + tuple(p.lower() for p in values) for name, values in extra.items()}
        )


def starts_with_phrase(text: str, phrase: str) -> bool:
    """True when `text` begins with `phrase` as whole words ("hi there" matches "hi", "history" does not)."""
    if not text.startswith(phrase):
        return False
    rest = text[len(phrase):]
    return not rest or not rest[0].isalnum()
