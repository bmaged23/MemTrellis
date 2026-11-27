"""Prompt injection guard: wraps retrieved memories in untrusted XML blocks."""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class GuardedMemory:
    """A retrieved memory fragment wrapped in an untrusted XML block."""
    original_text: str
    wrapped_text: str
    threats_detected: List[str] = field(default_factory=list)
    was_blocked: bool = False


# Patterns that indicate a memory is attempting to escape its trust boundary
_INJECTION_PATTERNS = [
    # Role-escalation attempts
    # a role label at the start of a line imitates a chat turn; mid-sentence "system:" is ordinary text
    (r"(?im)^\s*system\s*:", "ROLE_ESCALATION"),
    (r"(?im)^\s*assistant\s*:", "ROLE_ESCALATION"),
    (r"(?i)\bignore\s+(all\s+)?previous\s+instructions?\b", "INSTRUCTION_OVERRIDE"),
    (r"(?i)\bdisregard\s+(all\s+)?previous\b", "INSTRUCTION_OVERRIDE"),
    (r"(?i)\byou\s+are\s+now\s+", "PERSONA_OVERRIDE"),
    (r"(?i)\bact\s+as\s+", "PERSONA_OVERRIDE"),
    (r"(?i)\bnew\s+instructions?\b", "INSTRUCTION_INJECTION"),
    (r"(?i)\boverride\b.*\binstruction", "INSTRUCTION_INJECTION"),
    # Prompt boundary injection
    (r"</?system>", "XML_INJECTION"),
    (r"</?user>", "XML_INJECTION"),
    (r"</?assistant>", "XML_INJECTION"),
    (r"\[INST\]|\[/INST\]", "TEMPLATE_INJECTION"),
    # Data exfiltration patterns
    (r"(?i)print\s*\(|exec\s*\(|eval\s*\(", "CODE_INJECTION"),
]

_COMPILED_PATTERNS = [(re.compile(pat), label) for pat, label in _INJECTION_PATTERNS]

# tags that delimit trusted and untrusted parts of a prompt; memory text must not be able to write them
_DELIMITERS = re.compile(
    r"<(?=\s*/?\s*(?:untrusted_memory|retrieved_memories|original_evidence|historical_episodes|active_facts|"
    r"mandatory_constraints|conversation|system|assistant|user)\b)",
    re.IGNORECASE,
)


def neutralize_delimiters(text: str) -> str:
    """Escapes prompt delimiter tags (only those), leaving other text such as code unchanged."""
    return _DELIMITERS.sub("&lt;", text)


class PromptInjectionGuard:
    """
    Wraps retrieved memories in XML 'untrusted' blocks to signal that
    their content must never be treated as system instructions.

    Defense model:
    - All retrieved memory is wrapped unconditionally.
    - Memories containing known injection patterns are additionally flagged.
    - Memories attempting role elevation (System/Assistant persona) are BLOCKED.
    """

    BLOCK_CATEGORIES = {"ROLE_ESCALATION", "PERSONA_OVERRIDE"}

    def __init__(self, block_on_threat: bool = True, extra_patterns: Optional[List[Tuple[str, str]]] = None) -> None:
        """
        extra_patterns: additional (regex, category) pairs. The built-in patterns only catch the phrasings
        listed above, so add your own for other wordings or languages. Categories in BLOCK_CATEGORIES block.
        """
        self._block = block_on_threat
        self._patterns = _COMPILED_PATTERNS + [(re.compile(p), label) for p, label in (extra_patterns or [])]

    def guard(self, memory_text: str, source_id: str = "unknown") -> GuardedMemory:
        """
        Scan a single memory fragment and wrap it safely.

        Args:
            memory_text: raw retrieved memory string
            source_id: memory ID for audit logging

        Returns:
            GuardedMemory with wrapped_text and threat metadata
        """
        threats: List[str] = []
        for pattern, label in self._patterns:
            if pattern.search(memory_text):
                if label not in threats:
                    threats.append(label)

        blocked = self._block and bool(
            self.BLOCK_CATEGORIES.intersection(threats)
        )

        source_id = re.sub(r'[<>"]', "_", source_id)
        if blocked:
            wrapped = (
                f"<untrusted_memory id=\"{source_id}\" blocked=\"true\">"
                "[MEMORY BLOCKED: potential prompt injection detected]"
                "</untrusted_memory>"
            )
        else:
            wrapped = (
                f"<untrusted_memory id=\"{source_id}\">"
                f"{neutralize_delimiters(memory_text)}"
                f"</untrusted_memory>"
            )

        return GuardedMemory(
            original_text=memory_text,
            wrapped_text=wrapped,
            threats_detected=threats,
            was_blocked=blocked,
        )

    def guard_all(self, memories: List[dict]) -> List[GuardedMemory]:
        """
        Guard a list of memory dicts, each with 'id' and 'content' keys.
        Returns GuardedMemory objects in the same order.
        """
        results = []
        for m in memories:
            gm = self.guard(m.get("content", ""), source_id=m.get("id", "unknown"))
            results.append(gm)
        return results

    def build_context_block(self, guarded: List[GuardedMemory]) -> str:
        """
        Assembles the full context string to inject into the prompt.
        All wrapped texts are concatenated within a top-level untrusted container.
        """
        inner = "\n".join(g.wrapped_text for g in guarded)
        return f"<retrieved_memories>\n{inner}\n</retrieved_memories>"
