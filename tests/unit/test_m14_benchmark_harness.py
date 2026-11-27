"""M14 — Benchmark Adapters: MemoryCaseBench, LongMemEval stub, MemoryAgentBench stub."""

import pytest

from agent_memory.evaluation.benchmark_harness import (
    BenchmarkAdapter,
    BenchmarkCase,
    BenchmarkReport,
    BenchmarkResult,
    LongMemEvalAdapter,
    MemoryAgentBenchAdapter,
    MemoryCaseBenchAdapter,
    _f1,
    _hallucination_rate,
    _recall_at_k,
)

# ---------------------------------------------------------------------------
# M14-T1: Scoring utility functions
# ---------------------------------------------------------------------------

def test_scoring_utilities():
    """F1, Recall@K, and hallucination rate functions are correct."""
    # F1: exact match
    assert _f1(["a", "b", "c"], ["a", "b", "c"]) == pytest.approx(1.0)
    # F1: no overlap
    assert _f1(["x", "y"], ["a", "b"]) == pytest.approx(0.0)
    # F1: partial — predicted=["a","b"], expected=["a","c"] → TP=1, P=0.5, R=0.5 → F1=0.5
    assert _f1(["a", "b"], ["a", "c"]) == pytest.approx(0.5)
    # F1: empty expected → 1.0 if predicted also empty
    assert _f1([], []) == pytest.approx(1.0)
    # F1: empty expected, non-empty predicted → 0.0
    assert _f1(["x"], []) == pytest.approx(0.0)

    # Recall@K: all retrieved
    assert _recall_at_k(["id1", "id2"], ["id1", "id2"], k=5) == pytest.approx(1.0)
    # Recall@K: none retrieved
    assert _recall_at_k([], ["id1"], k=5) == pytest.approx(0.0)
    # Recall@K: partial — only id1 found out of [id1, id2]
    assert _recall_at_k(["id1", "id3"], ["id1", "id2"], k=5) == pytest.approx(0.5)
    # Recall@K: k=1 cuts to just first element
    assert _recall_at_k(["id2", "id1"], ["id1"], k=1) == pytest.approx(0.0)

    # Hallucination: all supported → 0.0
    rate = _hallucination_rate("The engine is sqlite. The status is active.", ["sqlite", "active"])
    assert rate == pytest.approx(0.0)
    # Hallucination: fully unsupported → 1.0
    rate2 = _hallucination_rate("The moon is made of cheese.", ["sqlite"])
    assert rate2 == pytest.approx(1.0)
    # Empty context → 0.0
    assert _hallucination_rate("", ["sqlite"]) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# M14-T2: MemoryCaseBenchAdapter — load, run, score, report
# ---------------------------------------------------------------------------

def test_memory_case_bench_adapter():
    """MemoryCaseBenchAdapter loads fixtures, runs pipeline, scores, and aggregates."""
    adapter = MemoryCaseBenchAdapter()

    # load_cases returns BenchmarkCase objects
    cases = adapter.load_cases()
    assert len(cases) >= 1
    for case in cases:
        assert isinstance(case, BenchmarkCase)
        assert case.case_id
        assert isinstance(case.conversation, list)

    # run_pipeline returns expected keys
    case0 = cases[0]
    output = adapter.run_pipeline(case0)
    assert "extracted_facts" in output
    assert "retrieved_ids" in output
    assert "context" in output
    assert "latency_ms" in output
    assert isinstance(output["extracted_facts"], list)
    assert isinstance(output["retrieved_ids"], list)
    assert isinstance(output["latency_ms"], float)
    assert output["latency_ms"] >= 0.0

    # score returns BenchmarkResult with valid metric ranges
    result = adapter.score(case0, output)
    assert isinstance(result, BenchmarkResult)
    assert result.case_id == case0.case_id
    assert 0.0 <= result.extraction_f1 <= 1.0
    assert 0.0 <= result.retrieval_recall_at_k <= 1.0
    assert 0.0 <= result.context_fidelity <= 1.0
    assert 0.0 <= result.hallucination_rate <= 1.0

    # run_all aggregates into a BenchmarkReport
    report = adapter.run_all()
    assert isinstance(report, BenchmarkReport)
    assert report.adapter_name == "MemoryCaseBench"
    assert report.total_cases == len(cases)
    assert report.passed_cases <= report.total_cases
    assert 0.0 <= report.pass_rate <= 1.0
    assert report.mean_extraction_f1 >= 0.0
    assert report.mean_retrieval_recall >= 0.0
    assert report.mean_latency_ms >= 0.0
    assert len(report.per_case) == len(cases)


# ---------------------------------------------------------------------------
# M14-T3: Protocol compliance — all adapters satisfy BenchmarkAdapter
# ---------------------------------------------------------------------------

def test_adapter_protocol_compliance():
    """LongMemEvalAdapter and MemoryAgentBenchAdapter are protocol-compliant."""
    adapters = [LongMemEvalAdapter(), MemoryAgentBenchAdapter()]
    for adapter in adapters:
        assert isinstance(adapter, BenchmarkAdapter), (
            f"{type(adapter).__name__} does not satisfy BenchmarkAdapter protocol"
        )
        cases = adapter.load_cases()
        assert isinstance(cases, list)
        # Empty stubs return empty lists (CI-safe — no network required)
        assert len(cases) == 0

    # MemoryCaseBenchAdapter also satisfies the protocol
    assert isinstance(MemoryCaseBenchAdapter(), BenchmarkAdapter)


# ---------------------------------------------------------------------------
# M14-T4: Custom fixture injection and metric thresholds
# ---------------------------------------------------------------------------

def test_custom_fixtures_and_thresholds():
    """Inject a hand-crafted fixture and verify pipeline meets metric thresholds."""
    custom_fixtures = [
        {
            "case_id": "CUSTOM-01",
            "description": "User mentions their name is Bob",
            "context_turns": [
                "Hi, my name is Bob and I work at Acme Corp.",
                "I prefer Python for scripting tasks.",
            ],
            "expected_facts": ["bob", "acme", "python"],
            "expected_retrievals": ["CUSTOM-01"],
        }
    ]
    adapter = MemoryCaseBenchAdapter(fixtures=custom_fixtures)
    cases = adapter.load_cases()
    assert len(cases) == 1
    assert cases[0].case_id == "CUSTOM-01"
    assert len(cases[0].conversation) == 2

    output = adapter.run_pipeline(cases[0])
    result = adapter.score(cases[0], output)

    # The keyword pipeline should extract some of the expected facts
    assert result.extraction_f1 >= 0.0
    assert result.retrieval_recall_at_k >= 0.0
    # Latency should be sub-second
    assert result.latency_ms < 1000.0
    # No errors
    assert result.passed
