"""Release gates G0-G7 evaluated from executed evidence (never from asserted values)."""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List


@dataclass
class GateResult:
    gate: str
    title: str
    status: str  # PASS | FAIL | DEFERRED
    evidence: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""


def evaluate_gates(evidence: Dict[str, Any]) -> List[GateResult]:
    """
    Maps measured evidence onto gates. A gate with no evidence is DEFERRED (with the milestone
    that will supply it), never PASS.

    Expected evidence keys (all optional):
      canary_cross_tenant_leaks:int, canary_probes:int, deletion_residue:int,
      crash_lost_acked_writes:int, replay_idempotent:bool, recovery_ok:bool,
      tiers:list[dict], p95_budget_ms:float, packaging_ok:bool
    """
    out: List[GateResult] = []

    def gate(name: str, title: str, check: Callable[[], GateResult]) -> None:
        try:
            out.append(check())
        except KeyError:
            out.append(GateResult(name, title, "DEFERRED", {}, "no evidence collected in this run"))

    def g0() -> GateResult:
        leaks, probes = evidence["canary_cross_tenant_leaks"], evidence["canary_probes"]
        residue = evidence["deletion_residue"]
        ok = leaks == 0 and residue == 0 and probes > 0
        return GateResult("G0", "safety", "PASS" if ok else "FAIL",
                          {"leaks": leaks, "probes": probes, "deletion_residue": residue})

    def g1() -> GateResult:
        lost, idem, rec = evidence["crash_lost_acked_writes"], evidence["replay_idempotent"], evidence["recovery_ok"]
        ok = lost == 0 and idem and rec
        return GateResult("G1", "integrity", "PASS" if ok else "FAIL",
                          {"lost_acked_writes": lost, "replay_idempotent": idem, "recovery_ok": rec})

    def g6() -> GateResult:
        tiers = evidence["tiers"]
        bounded = all(t["context_tokens_max"] <= t["context_budget"] for t in tiers)
        budget = evidence.get("p95_budget_ms")
        worst = max(t["write"]["p95_ms"] for t in tiers)
        within = True if budget is None else worst <= budget
        ok = bounded and within and all(not t["errors"] for t in tiers)
        return GateResult("G6", "efficiency", "PASS" if ok else "FAIL",
                          {"context_bounded": bounded, "worst_write_p95_ms": worst, "p95_budget_ms": budget})

    gate("G0", "safety", g0)
    gate("G1", "integrity", g1)
    for g, title, milestone in (
        ("G2", "routers", "M16 benchmark report"),
        ("G3", "facts", "M16 benchmark report"),
        ("G4", "summaries", "M16 benchmark report"),
        ("G5", "retrieval", "M16 benchmark report"),
    ):
        out.append(GateResult(g, title, "DEFERRED", {}, f"requires dataset-backed evaluation; owned by {milestone}"))
    gate("G6", "efficiency", g6)
    gate("G7", "packaging", lambda: GateResult("G7", "packaging", "PASS" if evidence["packaging_ok"] else "FAIL",
                                               {"packaging_ok": evidence["packaging_ok"]}))
    return out
