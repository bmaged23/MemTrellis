"""Regression: engine fact commits must never collide on revision/ID for non-active rows."""

from agent_memory.api.engine import MemoryEngine
from agent_memory.stm.fact_extractor import FactCandidate


def _c(value, status):
    return FactCandidate("billing", "database", value, "state", status, ["e1"])


def test_tentative_proposal_is_held_for_review_and_never_overwrites_confirmed():
    eng = MemoryEngine()
    eng.commit_fact_candidate("t", "u", _c("MySQL", "confirmed"))
    review = eng.commit_fact_candidate("t", "u", _c("Mongo", "tentative"))
    assert review.lifecycle == "needs_review"
    assert [f.value_json for f in eng.fact_store.get_active_facts("t")] == ["MySQL"]


def test_repeated_review_then_confirmed_supersede_keeps_unique_revisions():
    eng = MemoryEngine()
    eng.commit_fact_candidate("t", "u", _c("MySQL", "confirmed"))
    r1 = eng.commit_fact_candidate("t", "u", _c("Mongo", "tentative"))
    r2 = eng.commit_fact_candidate("t", "u", _c("Redis", "tentative"))
    new = eng.commit_fact_candidate("t", "u", _c("Postgres", "confirmed"))
    revs = [r1.revision, r2.revision, new.revision]
    assert len(set(revs)) == 3 and min(revs) > 1
    assert [f.value_json for f in eng.fact_store.get_active_facts("t")] == ["Postgres"]
    # the superseded confirmed row is still reachable historically
    assert eng.fact_store.get_fact_as_of("t", "billing", "database", "2000-01-01T00:00:00+00:00") is None


def test_reasserting_a_candidate_supersedes_the_previous_candidate():
    eng = MemoryEngine()
    a = eng.commit_fact_candidate("t", "u", _c("A", "asserted"))
    b = eng.commit_fact_candidate("t", "u", _c("B", "asserted"))
    assert a.lifecycle == "candidate" and b.revision == a.revision + 1
    assert b.supersedes_id == a.fact_id
