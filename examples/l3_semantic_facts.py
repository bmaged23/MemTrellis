"""L3 Semantic: structured facts with supersession and point-in-time ("as-of") reads."""

import asyncio

from agent_memory.api.engine import MemoryEngine
from agent_memory.stm.fact_extractor import FactCandidate


def main() -> None:
    engine = MemoryEngine(db_path=":memory:", level=3)
    first = engine.ingest("acme", "alice", "conv-1", "user", "We use MySQL for billing.")
    second = engine.ingest("acme", "alice", "conv-1", "user", "Actually we migrated billing to PostgreSQL.")

    def candidate(value: str, event_id: str) -> FactCandidate:
        return FactCandidate(entity_id="billing", attribute="database", value_json=value,
                             claim_type="state", assertion_status="confirmed", source_event_ids=[event_id])

    engine.commit_fact_candidate("acme", "alice", candidate("MySQL", first.event_id), conversation_id="conv-1")
    engine.commit_fact_candidate("acme", "alice", candidate("PostgreSQL", second.event_id), conversation_id="conv-1")

    active = engine.fact_store.get_active_facts("acme")
    print("active:", [(f.entity_id, f.attribute, f.value_json, f"rev{f.revision}") for f in active])

    result = asyncio.run(engine.retrieve("acme", "what is the current database setting?"))
    print("route:", result["branch"].value, result["depth"], "->", [f.value_json for f in result["facts"]])
    engine.close()


if __name__ == "__main__":
    main()
