"""A TokenCounter that follows the protocol exactly (model is required) must work everywhere."""

from agent_memory.core.models import Event
from agent_memory.stm.episodes import ChunkProcessor, EpisodeBoundaryDetector, EpisodeTracker


class _Strict:
    def count_text(self, text, *, model):
        return len(text.split())

    def count_messages(self, messages, *, model):
        return sum(self.count_text(m["content"], model=model) for m in messages)


def test_chunking_and_boundaries_pass_the_model_argument():
    events = [Event(f"e{i}", "t", "u", "c", i, "user", "now", content="word " * 50) for i in range(6)]
    chunks = ChunkProcessor(_Strict(), min_tokens_per_chunk=10, max_tokens_per_chunk=80).chunk_events("ep", events)
    assert len(chunks) > 1
    episode = EpisodeTracker("ep", "t", "u", "c", "topic")
    assert EpisodeBoundaryDetector(_Strict(), token_threshold=10).evaluate_turn(episode, events)[0] == "CLOSE"
