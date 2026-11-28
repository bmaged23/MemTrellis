# Source code map

Import name: `agent_memory`. Start at [`api/engine.py`](api/engine.py).

| Package | Responsibility |
|---|---|
| [`api/`](api/) | `MemoryEngine` and tenant-locked sessions |
| [`storage/`](storage/) | SQLite: message ledger, facts, episodes and vectors |
| [`stm/`](stm/) | Short-term memory: episodes, summaries, fact extraction and routing |
| [`ltm/`](ltm/) | Long-term store, promotion and retrieval |
| [`consolidation/`](consolidation/) | Fact reconciliation, relations |
| [`indexing/`](indexing/) | Keyword and vector search, index outbox |
| [`retrieval/`](retrieval/) | Query planner, prompt builder, adaptive retriever |
| [`security/`](security/) | Injection guard, redaction, deletion, access rules |
| [`core/`](core/) | Models, interfaces, text handling, budgets |
| [`integrations/`](integrations/) | OpenAI-compatible and Hugging Face adapters |
| [`server/`](server/) | Optional HTTP service |
| [`reliability/`](reliability/) | Load, latency, backup and restore, release gates |
| [`evaluation/`](evaluation/) | Benchmark harness used by the tests |
| [`testing/`](testing/) | Stand-in providers |

Which parts the engine uses automatically: [architecture overview](../../docs/architecture/overview.md#3-components).
