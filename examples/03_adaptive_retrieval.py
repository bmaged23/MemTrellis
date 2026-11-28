"""L5 Adaptive: durable LTM, fast-path exact lookup, hybrid search, abstention and traces."""

import asyncio

from agent_memory.api.engine import MemoryEngine
from agent_memory.ltm.persistence import LTMStore
from agent_memory.retrieval.adaptive_router import AdaptiveRetriever, QueryBudget
from agent_memory.stm.fact_extractor import FactCandidate


async def main() -> None:
    engine = MemoryEngine(db_path=":memory:", level=5)
    ltm = LTMStore(":memory:")

    evt = engine.ingest("acme", "alice", "conv-1", "user", "The billing service deploys to eu-west-1.", project_id="p1")
    fact = engine.commit_fact_candidate(
        "acme", "alice",
        FactCandidate("billing", "region", "eu-west-1", "state", "confirmed", [evt.event_id]),
        project_id="p1", conversation_id="conv-1",
    )
    ltm.promote_fact(fact)

    retriever = AdaptiveRetriever(ltm_store=ltm, dual_index=engine.dual_index)
    for query in ("billing region", "what did we decide about the quarterly offsite?"):
        out = await retriever.retrieve_adaptive("acme", query, project_id="p1", budget=QueryBudget())
        print(f"{query!r}: stage={out.stage_reached.value} abstain={out.abstain} "
              f"facts={[f.value_json for f in out.facts]} traces={[t.path_name for t in out.counterfactual_traces]}")
    engine.close()
    ltm.close()


if __name__ == "__main__":
    asyncio.run(main())
