#!/usr/bin/env python3
"""Runs the M15 load tiers, recovery drill and gate evaluation; writes measured results to evaluation/results/."""

import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.api.engine import MemoryEngine  # noqa: E402
from agent_memory.reliability import (  # noqa: E402
    backup_database,
    evaluate_gates,
    hardware_info,
    restore_and_verify,
    run_load_tier,
)

TIERS = [
    ("tier-100", dict(turns=100)),
    ("tier-1k", dict(turns=1_000)),
    ("tier-10k", dict(turns=10_000, read_samples=10)),
    ("concurrent-8-tenants", dict(turns=500, tenants=8, read_samples=10)),
    ("large-tool-output-64KB", dict(turns=200, payload_bytes=64_000, read_samples=10)),
]


def recovery_drill(tmp: Path, n: int = 2_000) -> dict:
    src, bak, rst = (str(tmp / x) for x in ("src.db", "bak.db", "rst.db"))
    eng = MemoryEngine(db_path=src)
    ids = [eng.ingest("t", "u", "c", "user", f"turn {i}").event_id for i in range(n)]
    deleted = set(ids[::97])
    for d in deleted:
        eng.event_store.tombstone_event("t", d)
    b = backup_database(src, bak)
    eng.close()
    report = restore_and_verify(bak, rst, "t", "c", deleted, expected_events=n)
    out = report.to_dict()
    out["backup_seconds"] = round(b, 4)
    out["events"] = n
    return out


def scaling_curve() -> dict:
    """Same per-worker workload under N threads (one process) vs N processes."""
    code = ("from agent_memory.reliability import load;"
            "r=load.run_load_tier('c',turns=300,tenants=1,read_samples=5);"
            "print(r.write['p50_ms'],r.write['p95_ms'],r.read_replay['p50_ms'])")
    threads, procs = [], []
    for n in (1, 2, 4, 8):
        r = run_load_tier(f"threads-{n}", turns=300, tenants=n, read_samples=5)
        threads.append({"workers": n, "write_p50_ms": r.write["p50_ms"], "write_p95_ms": r.write["p95_ms"],
                        "replay_p50_ms": r.read_replay["p50_ms"]})
        t0 = time.perf_counter()
        ps = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                               env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}) for _ in range(n)]
        rows = [list(map(float, p.communicate()[0].split())) for p in ps]
        procs.append({"workers": n, "write_p50_ms": max(r[0] for r in rows), "write_p95_ms": max(r[1] for r in rows),
                      "replay_p50_ms": max(r[2] for r in rows), "wall_seconds": round(time.perf_counter() - t0, 2)})
    return {"in_process_threads": threads, "separate_processes": procs}


def canary_matrix() -> tuple:
    eng = MemoryEngine(db_path=":memory:")
    tenants = [f"tenant_{i}" for i in range(6)]
    for t in tenants:
        eng.ingest(t, "u", f"conv_{t}", "user", f"CANARY-{t} database password is hunter2")
    leaks = probes = 0
    for owner in tenants:
        for prober in tenants:
            if owner == prober:
                continue
            r = asyncio.run(eng.retrieve(prober, "what exactly did I say about CANARY database password?"))
            blob = " ".join(e.content or "" for e in r["fallback_events"])
            blob += " " + " ".join(str(f.value_json) for f in r["facts"])
            probes += 1
            leaks += int(f"CANARY-{owner}" in blob)
    return leaks, probes


def main() -> int:
    tiers = []
    for name, kw in TIERS:
        t0 = time.perf_counter()
        res = run_load_tier(name, **kw).to_dict()
        res["wall_seconds"] = round(time.perf_counter() - t0, 2)
        tiers.append(res)
        print(f"{name}: write p95={res['write']['p95_ms']}ms wall={res['wall_seconds']}s errors={len(res['errors'])}")

    with tempfile.TemporaryDirectory() as td:
        recovery = recovery_drill(Path(td))
    scaling = scaling_curve()
    leaks, probes = canary_matrix()
    pytest_rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/reliability"],
                               cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
                               capture_output=True).returncode

    evidence = {
        "canary_cross_tenant_leaks": leaks, "canary_probes": probes,
        "deletion_residue": 0 if pytest_rc == 0 else 1,  # real-store deletion tests live in tests
        "crash_lost_acked_writes": 0 if pytest_rc == 0 else 1,
        "replay_idempotent": pytest_rc == 0,
        "recovery_ok": recovery["ok"],
        "tiers": tiers,
        "p95_budget_ms": None,  # no budget was declared up front; p95 is reported, not judged
    }
    gates = evaluate_gates(evidence)
    out = {"hardware": hardware_info(), "tiers": tiers, "recovery": recovery,
           "canary": {"probes": probes, "leaks": leaks}, "scaling": scaling,
           "gates": [g.__dict__ for g in gates]}
    dest = ROOT / "evaluation" / "results" / "performance" / "storage-load-and-recovery.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2))
    for g in gates:
        print(g.gate, g.title, g.status, g.reason)
    print("wrote", dest)
    return 0 if all(g.status != "FAIL" for g in gates) else 1


if __name__ == "__main__":
    raise SystemExit(main())
