"""Command line entry point: ``python -m agent_memory {version,smoke}``."""

import argparse
import asyncio
import sys
from typing import List, Optional

from agent_memory import __version__


def _smoke() -> int:
    """Offline end-to-end check: ingest -> integrity -> bounded context -> tenant isolation."""
    from agent_memory.api.engine import MemoryEngine

    engine = MemoryEngine(db_path=":memory:")
    try:
        engine.ingest("t1", "u", "c", "user", "smoke test message")
        engine.ingest("t2", "u", "c", "user", "another tenant")
        checks = {
            "ledger_integrity": engine.event_store.verify_integrity("t1", "c"),
            "tenant_isolation": all(e.tenant_id == "t1" for e in engine.event_store.replay_events("t1", "c")),
        }
        messages, manifest = asyncio.run(engine.build_context("t1", "c"))
        checks["context_bounded"] = manifest.used_tokens <= manifest.total_budget and len(messages) == 1
    finally:
        engine.close()
    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    return 0 if all(checks.values()) else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="agent_memory", description="MemTrellis memory layer")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("version", help="print the package version")
    sub.add_parser("smoke", help="run an offline end-to-end self check")
    args = parser.parse_args(argv)
    if args.cmd == "version":
        print(__version__)
        return 0
    return _smoke()


if __name__ == "__main__":
    sys.exit(main())
