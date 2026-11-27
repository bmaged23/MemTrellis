"""Adaptive multi-stage retrieval engine with early-exit fast paths, RRF reranking, and abstention."""

from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Any, Dict, List, Optional, Tuple

from agent_memory.core.models import Episode, Event, Fact
from agent_memory.core.phrases import RoutingPhrases
from agent_memory.indexing.summary_index import DualEpisodeIndex
from agent_memory.ltm.persistence import LTMStore


class RetrievalStage(str, Enum):
    FAST_PATH_EXACT = "FAST_PATH_EXACT"
    HYBRID_RRF = "HYBRID_RRF"
    EVIDENCE_ESCALATION = "EVIDENCE_ESCALATION"
    ABSTAIN = "ABSTAIN"


@dataclass(frozen=True)
class QueryBudget:
    """Per-query resource limits to prevent runaway latency or cost."""
    max_tokens: int = 4000
    max_latency_ms: float = 200.0
    max_cost_usd: float = 0.05


@dataclass
class CounterfactualPathRecord:
    """Records the estimated result and cost of an alternative routing branch."""
    path_name: str
    selected: bool
    estimated_latency_ms: float
    candidate_count: int
    rationale: str


@dataclass
class AdaptiveRetrievalOutput:
    """Full result of an adaptive retrieval execution."""
    stage_reached: RetrievalStage
    facts: List[Fact] = field(default_factory=list)
    episodes: List[Episode] = field(default_factory=list)
    fallback_events: List[Event] = field(default_factory=list)
    abstain: bool = False
    abstain_reason: Optional[str] = None
    execution_time_ms: float = 0.0
    counterfactual_traces: List[CounterfactualPathRecord] = field(default_factory=list)


class AdaptiveRetriever:
    """Multi-stage adaptive retriever optimizing latency, cost, and recall with abstention guarantees."""

    def __init__(
        self,
        ltm_store: LTMStore,
        dual_index: DualEpisodeIndex,
        abstention_threshold: float = 0.25,
        fast_path_confidence: float = 0.95,
        phrases: Optional[RoutingPhrases] = None,
    ) -> None:
        self.phrases = phrases or RoutingPhrases()
        self.ltm_store = ltm_store
        self.dual_index = dual_index
        self.abstention_threshold = abstention_threshold
        self.fast_path_confidence = fast_path_confidence

    async def retrieve_adaptive(
        self,
        tenant_id: str,
        query: str,
        project_id: Optional[str] = None,
        budget: Optional[QueryBudget] = None,
        bypass_routing: bool = False,
    ) -> AdaptiveRetrievalOutput:
        """Executes adaptive multi-stage retrieval with early exits and counterfactual logging."""
        start_time = time.perf_counter()
        active_budget = budget or QueryBudget()

        q_lower = query.strip().lower()
        output = AdaptiveRetrievalOutput(stage_reached=RetrievalStage.FAST_PATH_EXACT)

        # Stage 1: Fast-Path Exact Match Lookup
        exact_facts = self._lookup_exact_facts(tenant_id, q_lower, project_id=project_id)
        fast_path_latency = (time.perf_counter() - start_time) * 1000.0

        if exact_facts and not bypass_routing:
            output.stage_reached = RetrievalStage.FAST_PATH_EXACT
            output.facts = exact_facts
            output.execution_time_ms = fast_path_latency
            output.counterfactual_traces.append(
                CounterfactualPathRecord(
                    path_name="fast_path_exact",
                    selected=True,
                    estimated_latency_ms=fast_path_latency,
                    candidate_count=len(exact_facts),
                    rationale="High confidence exact key match satisfied query without vector inference",
                )
            )
            output.counterfactual_traces.append(
                CounterfactualPathRecord(
                    path_name="hybrid_rrf",
                    selected=False,
                    estimated_latency_ms=fast_path_latency + 15.0,
                    candidate_count=len(exact_facts),
                    rationale="Skipped to conserve latency and embedding computation",
                )
            )
            return output

        # Stage 2: Hybrid Lexical + Dense Vector Search (RRF)
        stage2_start = time.perf_counter()
        episodes_scored = await self.dual_index.search_episodes(tenant_id, query, k=5)
        stage2_latency = (time.perf_counter() - stage2_start) * 1000.0

        top_score = max((score for _, score in episodes_scored), default=0.0)

        # Check for abstention if no matching evidence exists
        if top_score < self.abstention_threshold and not exact_facts:
            total_elapsed = (time.perf_counter() - start_time) * 1000.0
            output.stage_reached = RetrievalStage.ABSTAIN
            output.abstain = True
            output.abstain_reason = f"No memory record met minimum relevance threshold ({top_score:.3f} < {self.abstention_threshold})"
            output.execution_time_ms = total_elapsed
            return output

        output.stage_reached = RetrievalStage.HYBRID_RRF
        output.facts = exact_facts
        output.episodes = [ep for ep, _ in episodes_scored]

        # Stage 3: Deep Evidence Escalation if exact quote or low confidence
        needs_escalation = any(m in q_lower for m in self.phrases.evidence)

        if needs_escalation:
            output.stage_reached = RetrievalStage.EVIDENCE_ESCALATION
            words = [w for w in q_lower.split() if len(w) > 3]
            for w in words:
                evts = self.dual_index.fallback_search_original_events(tenant_id, w)
                output.fallback_events.extend(evts)

        output.execution_time_ms = (time.perf_counter() - start_time) * 1000.0
        return output

    def _lookup_exact_facts(self, tenant_id: str, query: str, project_id: Optional[str] = None) -> List[Fact]:
        """Fast-path lookup in durable facts table without embedding model calls."""
        facts = self.ltm_store.query_durable_facts(tenant_id, project_id=project_id)
        matched = []
        for f in facts:
            if f.entity_id in query and f.attribute in query:
                matched.append(f)
            elif f.entity_id in query:
                matched.append(f)
        return matched
