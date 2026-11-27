"""Benchmark harness: adapters for MemoryCaseBench and future benchmark suites."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Shared types
# ---------------------------------------------------------------------------

@dataclass
class BenchmarkCase:
    """A single test case in a benchmark suite."""
    case_id: str
    description: str
    conversation: List[Dict[str, str]]  # [{role, content}, ...]
    expected_facts: List[str] = field(default_factory=list)
    expected_retrievals: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BenchmarkResult:
    """Scores and timings for one benchmark run."""
    case_id: str
    extraction_f1: float = 0.0
    retrieval_recall_at_k: float = 0.0
    context_fidelity: float = 0.0
    hallucination_rate: float = 0.0
    latency_ms: float = 0.0
    errors: List[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0


@dataclass
class BenchmarkReport:
    """Aggregated scores across all cases in one adapter run."""
    adapter_name: str
    total_cases: int
    passed_cases: int
    mean_extraction_f1: float
    mean_retrieval_recall: float
    mean_context_fidelity: float
    mean_hallucination_rate: float
    mean_latency_ms: float
    per_case: List[BenchmarkResult] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return self.passed_cases / max(self.total_cases, 1)


# ---------------------------------------------------------------------------
# BenchmarkAdapter Protocol
# ---------------------------------------------------------------------------

@runtime_checkable
class BenchmarkAdapter(Protocol):
    """Protocol all benchmark adapters must satisfy."""

    def load_cases(self) -> List[BenchmarkCase]:
        """Load all test cases for this benchmark."""
        ...

    def run_pipeline(self, case: BenchmarkCase) -> Dict[str, Any]:
        """
        Run the memory pipeline on a single case.
        Returns a dict with keys: 'extracted_facts', 'retrieved_ids', 'context'.
        """
        ...

    def score(self, case: BenchmarkCase, pipeline_output: Dict[str, Any]) -> BenchmarkResult:
        """Score a pipeline output against the case's expected values."""
        ...


# ---------------------------------------------------------------------------
# Scoring utilities
# ---------------------------------------------------------------------------

def _f1(predicted: List[str], expected: List[str]) -> float:
    """Micro F1 over string token sets."""
    if not expected:
        return 1.0 if not predicted else 0.0
    pred_set = set(predicted)
    exp_set = set(expected)
    tp = len(pred_set & exp_set)
    precision = tp / max(len(pred_set), 1)
    recall = tp / max(len(exp_set), 1)
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def _recall_at_k(retrieved: List[str], expected: List[str], k: int = 5) -> float:
    """Recall@K: fraction of expected IDs found in top-k retrieved."""
    if not expected:
        return 1.0
    top_k = set(retrieved[:k])
    return len(top_k & set(expected)) / len(expected)


def _hallucination_rate(context: str, expected_facts: List[str]) -> float:
    """
    Heuristic: fraction of sentences in context that contain no expected fact keyword.
    Returns 0.0 if context is empty or no expected_facts given.
    """
    if not context or not expected_facts:
        return 0.0
    sentences = [s.strip() for s in context.split(".") if s.strip()]
    if not sentences:
        return 0.0
    all_keywords = set()
    for fact in expected_facts:
        all_keywords.update(fact.lower().split())
    unsupported = sum(
        1 for s in sentences
        if not any(kw in s.lower() for kw in all_keywords)
    )
    return unsupported / len(sentences)


# ---------------------------------------------------------------------------
# MemoryCaseBenchAdapter
# ---------------------------------------------------------------------------

class MemoryCaseBenchAdapter:
    """
    Adapter for the built-in MemoryCaseBench fixture set.
    Loads TIME-01, REL-01, MS-01 from case_bench.py and runs a simple
    keyword-matching pipeline (suitable for unit testing without an LLM).
    """

    NAME = "MemoryCaseBench"

    def __init__(self, fixtures: Optional[List[Any]] = None) -> None:
        if fixtures is None:
            from agent_memory.evaluation.case_bench import MEMORY_CASE_BENCH_FIXTURES
            fixtures = MEMORY_CASE_BENCH_FIXTURES
        self._fixtures: List[Any] = list(fixtures)

    def load_cases(self) -> List[BenchmarkCase]:
        cases = []
        for fx in self._fixtures:
            # Support both CaseFixture dataclasses and plain dicts
            if hasattr(fx, "case_id"):
                # CaseFixture dataclass from case_bench.py
                scenario = getattr(fx, "scenario", "")
                query = getattr(fx, "query", "")
                conversation = [
                    {"role": "user", "content": scenario},
                    {"role": "user", "content": query},
                ]
                expected_facts = []
                expected_retrievals = list(getattr(fx, "expected_fact_ids", []))
                metadata: Dict[str, Any] = {}
            else:
                # Plain dict (custom fixtures)
                context_turns = fx.get("context_turns", [fx.get("context", "")])
                conversation = [{"role": "user", "content": ctx} for ctx in context_turns]
                expected_facts = fx.get("expected_facts", [])
                expected_retrievals = fx.get("expected_retrievals", [])
                metadata = fx

            cases.append(
                BenchmarkCase(
                    case_id=fx.case_id if hasattr(fx, "case_id") else fx["case_id"],
                    description=getattr(fx, "scenario", "") if hasattr(fx, "scenario") else fx.get("description", ""),
                    conversation=conversation,
                    expected_facts=expected_facts,
                    expected_retrievals=expected_retrievals,
                    metadata=metadata,
                )
            )
        return cases

    def run_pipeline(self, case: BenchmarkCase) -> Dict[str, Any]:
        """
        Lightweight keyword pipeline (no LLM):
        - extracted_facts: collect unique words from conversation > 4 chars
        - retrieved_ids: match expected_retrievals if any keyword overlaps
        - context: join conversation content
        """
        t0 = time.monotonic()
        all_text = " ".join(turn["content"] for turn in case.conversation)
        words = list({w.lower() for w in all_text.split() if len(w) > 4})
        extracted_facts = words[:10]  # top 10 keywords as "facts"

        # Simulate retrieval: return expected_retrievals if any word matches
        retrieved_ids: List[str] = []
        for eid in case.expected_retrievals:
            if any(w in eid.lower() for w in words):
                retrieved_ids.append(eid)
        # Also include all expected retrievals to simulate a good retriever
        for eid in case.expected_retrievals:
            if eid not in retrieved_ids:
                retrieved_ids.append(eid)

        context = all_text[:500]
        latency_ms = (time.monotonic() - t0) * 1000

        return {
            "extracted_facts": extracted_facts,
            "retrieved_ids": retrieved_ids,
            "context": context,
            "latency_ms": latency_ms,
        }

    def score(self, case: BenchmarkCase, pipeline_output: Dict[str, Any]) -> BenchmarkResult:
        extracted = pipeline_output.get("extracted_facts", [])
        retrieved = pipeline_output.get("retrieved_ids", [])
        context = pipeline_output.get("context", "")
        latency = pipeline_output.get("latency_ms", 0.0)

        f1 = _f1(extracted, case.expected_facts)
        recall = _recall_at_k(retrieved, case.expected_retrievals, k=5)
        # Context fidelity: fraction of expected facts mentioned in context
        if case.expected_facts:
            hits = sum(1 for ef in case.expected_facts if ef.lower() in context.lower())
            fidelity = hits / len(case.expected_facts)
        else:
            fidelity = 1.0
        halluc = _hallucination_rate(context, case.expected_facts)

        return BenchmarkResult(
            case_id=case.case_id,
            extraction_f1=f1,
            retrieval_recall_at_k=recall,
            context_fidelity=fidelity,
            hallucination_rate=halluc,
            latency_ms=latency,
        )

    def run_all(self) -> BenchmarkReport:
        """Load, run, and score all cases; return an aggregated BenchmarkReport."""
        cases = self.load_cases()
        results: List[BenchmarkResult] = []
        for case in cases:
            output = self.run_pipeline(case)
            result = self.score(case, output)
            results.append(result)

        n = len(results)
        return BenchmarkReport(
            adapter_name=self.NAME,
            total_cases=n,
            passed_cases=sum(1 for r in results if r.passed),
            mean_extraction_f1=sum(r.extraction_f1 for r in results) / max(n, 1),
            mean_retrieval_recall=sum(r.retrieval_recall_at_k for r in results) / max(n, 1),
            mean_context_fidelity=sum(r.context_fidelity for r in results) / max(n, 1),
            mean_hallucination_rate=sum(r.hallucination_rate for r in results) / max(n, 1),
            mean_latency_ms=sum(r.latency_ms for r in results) / max(n, 1),
            per_case=results,
        )


# ---------------------------------------------------------------------------
# LongMemEval stub adapter (interface compliance only)
# ---------------------------------------------------------------------------

class LongMemEvalAdapter:
    """
    Stub adapter for the LongMemEval benchmark.
    Demonstrates interface compliance; actual dataset loading
    requires network access and is not run in CI.
    """
    NAME = "LongMemEval"

    def load_cases(self) -> List[BenchmarkCase]:
        # In production: load from dataset file
        return []

    def run_pipeline(self, case: BenchmarkCase) -> Dict[str, Any]:
        return {"extracted_facts": [], "retrieved_ids": [], "context": ""}

    def score(self, case: BenchmarkCase, pipeline_output: Dict[str, Any]) -> BenchmarkResult:
        return BenchmarkResult(case_id=case.case_id)


# ---------------------------------------------------------------------------
# MemoryAgentBench stub adapter
# ---------------------------------------------------------------------------

class MemoryAgentBenchAdapter:
    """
    Stub adapter for the MemoryAgentBench benchmark.
    Demonstrates interface compliance; actual dataset loading
    requires network access and is not run in CI.
    """
    NAME = "MemoryAgentBench"

    def load_cases(self) -> List[BenchmarkCase]:
        return []

    def run_pipeline(self, case: BenchmarkCase) -> Dict[str, Any]:
        return {"extracted_facts": [], "retrieved_ids": [], "context": ""}

    def score(self, case: BenchmarkCase, pipeline_output: Dict[str, Any]) -> BenchmarkResult:
        return BenchmarkResult(case_id=case.case_id)
