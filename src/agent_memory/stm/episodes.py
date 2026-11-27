"""Episode boundary detection, lifecycle management, and coherent chunk processing."""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from agent_memory.core.models import Event
from agent_memory.core.protocols import TokenCounter


class EpisodeStatus(str, Enum):
    OPEN = "open"
    PAUSED = "paused"
    CLOSED = "closed"
    REVISITED = "revisited"


class EpisodeIndexingState(str, Enum):
    PENDING = "pending"
    INDEXING = "indexing"
    INDEXED = "indexed"
    STALE = "stale"
    FAILED = "failed"


@dataclass
class EpisodeSpan:
    """Contiguous span of sequence ordinals within a conversation."""
    conversation_id: str
    start_seq: int
    end_seq: int


@dataclass
class EpisodeTracker:
    """Tracks active, paused, and closed episodes in STM."""
    episode_id: str
    tenant_id: str
    user_id: str
    conversation_id: str
    topic: str
    status: EpisodeStatus = EpisodeStatus.OPEN
    indexing_state: EpisodeIndexingState = EpisodeIndexingState.PENDING
    spans: List[EpisodeSpan] = field(default_factory=list)
    summary_text: Optional[str] = None
    created_at: str = ""

    def add_span(self, start_seq: int, end_seq: int) -> None:
        self.spans.append(
            EpisodeSpan(
                conversation_id=self.conversation_id,
                start_seq=start_seq,
                end_seq=end_seq,
            )
        )


@dataclass(frozen=True)
class EventChunk:
    """Coherent slice of events ready for summarization and embedding."""
    chunk_id: str
    episode_id: str
    start_seq: int
    end_seq: int
    events: List[Event]
    token_count: int


class EpisodeBoundaryDetector:
    """Evaluates conversation dynamics to manage episode lifecycle transitions."""

    def __init__(
        self,
        token_counter: TokenCounter,
        token_threshold: int = 2500,
        max_digression_turns: int = 2,
    ) -> None:
        self.token_counter = token_counter
        self.token_threshold = token_threshold
        self.max_digression_turns = max_digression_turns

    def evaluate_turn(
        self,
        active_episode: Optional[EpisodeTracker],
        current_events: List[Event],
        explicit_topic: Optional[str] = None,
        is_milestone: bool = False,
        is_digression: bool = False,
        resumed_episode_id: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """
        Determines the lifecycle action for the turn:
        Returns (action, rationale). Actions: 'CONTINUE', 'PAUSE', 'RESUME', 'CLOSE'.
        """
        if not active_episode or active_episode.status == EpisodeStatus.CLOSED:
            return "NEW", "No open episode exists"

        if is_digression:
            return "PAUSE", "Short digression detected; pausing active episode"

        if resumed_episode_id and resumed_episode_id == active_episode.episode_id:
            return "RESUME", "Resuming previously paused episode"

        if explicit_topic and explicit_topic.lower() != active_episode.topic.lower():
            return "CLOSE", f"Explicit topic switch from '{active_episode.topic}' to '{explicit_topic}'"

        if is_milestone:
            return "CLOSE", "Confirmed task milestone reached"

        # Check token pressure threshold
        messages = [{"role": e.role, "content": e.content or ""} for e in current_events]
        total_tokens = self.token_counter.count_messages(messages, model="")
        if total_tokens >= self.token_threshold:
            return "CLOSE", f"Token threshold {self.token_threshold} exceeded (current: {total_tokens})"

        return "CONTINUE", "Within current topic and token budget"


class ChunkProcessor:
    """Segments coherent turns into chunks preserving tool-call pairs and code boundaries."""

    def __init__(
        self,
        token_counter: TokenCounter,
        min_tokens_per_chunk: int = 150,
        max_tokens_per_chunk: int = 1000,
        overlap_events: int = 1,
    ) -> None:
        self.token_counter = token_counter
        self.min_tokens_per_chunk = min_tokens_per_chunk
        self.max_tokens_per_chunk = max_tokens_per_chunk
        self.overlap_events = overlap_events

    def chunk_events(self, episode_id: str, events: List[Event]) -> List[EventChunk]:
        """Partitions an event list into chunks with exact coverage and unbroken tool pairs."""
        if not events:
            return []

        # Step 1: Group into atomic units (preserving assistant tool-call + tool pairs)
        atomic_units = self._group_atomic_units(events)

        chunks: List[EventChunk] = []
        current_units: List[List[Event]] = []
        current_tokens = 0
        chunk_idx = 0

        for unit in atomic_units:
            unit_msgs = [{"role": e.role, "content": e.content or ""} for e in unit]
            unit_tokens = self.token_counter.count_messages(unit_msgs, model="")

            # If adding this unit exceeds max_tokens and we already have minimum tokens, finalize chunk
            if current_tokens + unit_tokens > self.max_tokens_per_chunk and current_tokens >= self.min_tokens_per_chunk:
                chunk_events_flat = [e for u in current_units for e in u]
                chunks.append(
                    EventChunk(
                        chunk_id=f"{episode_id}_chk_{chunk_idx}",
                        episode_id=episode_id,
                        start_seq=chunk_events_flat[0].ordinal,
                        end_seq=chunk_events_flat[-1].ordinal,
                        events=chunk_events_flat,
                        token_count=current_tokens,
                    )
                )
                chunk_idx += 1

                # Apply overlap policy: keep trailing unit(s) if configured
                if self.overlap_events > 0 and len(current_units) >= self.overlap_events:
                    current_units = current_units[-self.overlap_events :]
                    overlap_flat = [e for u in current_units for e in u]
                    overlap_msgs = [{"role": e.role, "content": e.content or ""} for e in overlap_flat]
                    current_tokens = self.token_counter.count_messages(overlap_msgs, model="")
                else:
                    current_units = []
                    current_tokens = 0

            current_units.append(unit)
            current_tokens += unit_tokens

        # Finalize remaining units
        if current_units:
            chunk_events_flat = [e for u in current_units for e in u]
            chunks.append(
                EventChunk(
                    chunk_id=f"{episode_id}_chk_{chunk_idx}",
                    episode_id=episode_id,
                    start_seq=chunk_events_flat[0].ordinal,
                    end_seq=chunk_events_flat[-1].ordinal,
                    events=chunk_events_flat,
                    token_count=current_tokens,
                )
            )

        return chunks

    def verify_coverage(self, events: List[Event], chunks: List[EventChunk]) -> bool:
        """Verifies that all events are covered in the chunk sequence without omission."""
        if not events and not chunks:
            return True
        if not events or not chunks:
            return False

        covered_ordinals = set()
        for chk in chunks:
            for e in chk.events:
                covered_ordinals.add(e.ordinal)

        expected_ordinals = {e.ordinal for e in events}
        return expected_ordinals.issubset(covered_ordinals)

    def _group_atomic_units(self, events: List[Event]) -> List[List[Event]]:
        """Groups assistant tool calls and following tool outputs so they are never split."""
        units: List[List[Event]] = []
        i = 0
        n = len(events)
        while i < n:
            curr = events[i]
            if curr.role == "assistant" and i + 1 < n and events[i + 1].role == "tool":
                group = [curr]
                i += 1
                while i < n and events[i].role == "tool":
                    group.append(events[i])
                    i += 1
                units.append(group)
            else:
                units.append([curr])
                i += 1
        return units
