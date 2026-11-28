# Examples

All run offline with no model or API key.

```bash
pip install .                      # from the repository root
python examples/01_message_ledger.py
```

| Example | Shows |
|---|---|
| [01 · Message ledger](01_message_ledger.py) | Storing turns, a token-bounded prompt, integrity check |
| [02 · Facts and history](02_facts_and_history.py) | Structured facts, replacing an old value, reading current state |
| [03 · Adaptive retrieval](03_adaptive_retrieval.py) | Long-term facts, fast lookup, and answering "I don't know" |

More: [usage guide](../docs/guides/usage-guide.md) · [HTTP API](../docs/api/README.md)
