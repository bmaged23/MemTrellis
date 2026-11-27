"""L1 Core STM: append-only ledger + bounded context. No LLM, no embeddings, no network."""

import asyncio

from agent_memory.api.engine import MemoryEngine


def main() -> None:
    engine = MemoryEngine(db_path=":memory:", level=1)
    for role, text in [("user", "Hi, I'm setting up the billing service."),
                       ("assistant", "Great - which database should it use?"),
                       ("user", "PostgreSQL 16 on port 5432.")]:
        engine.ingest("acme", "alice", "conv-1", role, text)

    messages, manifest = asyncio.run(
        engine.build_context("acme", "conv-1", system_instruction="You are a helpful assistant.")
    )
    print(f"context: {len(messages)} messages, {manifest.used_tokens}/{manifest.total_budget} tokens")
    print("ledger integrity:", engine.event_store.verify_integrity("acme", "conv-1"))
    engine.close()


if __name__ == "__main__":
    main()
