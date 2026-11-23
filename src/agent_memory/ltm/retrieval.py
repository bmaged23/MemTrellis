"""Long-Term Memory (LTM) retrieval engine with temporal queries, graph expansion, and alias resolution."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from agent_memory.consolidation.relationships import RelationshipManager
from agent_memory.core.models import Episode, Event, Fact
from agent_memory.ltm.persistence import LTMStore


@dataclass(frozen=True)
class RetrievalExplanation:
    """Auditable trace explaining why a memory record was selected."""
    record_id: str
    record_type: str
    match_strategy: str
    confidence: float
    relation_hops: int
    matched_term: str
    temporal_validity: Optional[str] = None


@dataclass
class LTMRetrievalResult:
    """Structured recall result containing facts, episodes, conflict sets, and explanation traces."""
    facts: List[Fact] = field(default_factory=list)
    episodes: List[Dict[str, Any]] = field(default_factory=list)
    conflict_sets: List[Dict[str, Any]] = field(default_factory=list)
    explanations: List[RetrievalExplanation] = field(default_factory=list)
    rewritten_query: Optional[str] = None


class LTMRetriever:
    """Executes long-range cross-conversation queries with temporal filtering and relation expansion."""

    def __init__(
        self,
        ltm_store: LTMStore,
        relationship_manager: Optional[RelationshipManager] = None,
        alias_map: Optional[Dict[str, str]] = None,
    ) -> None:
        self.ltm_store = ltm_store
        self.relationship_manager = relationship_manager or RelationshipManager()
        self.alias_map = alias_map or {
            "pg": "postgresql",
            "postgres": "postgresql",
            "db": "database",
            "k8s": "kubernetes",
        }

    def resolve_entity(self, token: str) -> str:
        """Resolves an informal entity alias to its canonical identifier."""
        clean = token.strip().lower()
        return self.alias_map.get(clean, clean)

    def rewrite_query(
        self,
        query: str,
        active_project_id: Optional[str] = None,
        recent_subject: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """Resolves ambiguous pronouns using scope-safe context without leaking other scopes."""
        q = query.strip()
        # Look for ambiguous pronouns like "its", "it", "the db", "the service"
        m = re.search(r"\b(its|it|the db|the database|the backend)\b", q, re.IGNORECASE)
        if m and recent_subject:
            rewritten = q[: m.start()] + recent_subject + q[m.end() :]
            return rewritten, f"Resolved pronoun '{m.group(0)}' to '{recent_subject}'"
        return q, None

    def retrieve_with_expansion(
        self,
        tenant_id: str,
        query: str,
        project_id: Optional[str] = None,
        as_of_time: Optional[str] = None,
        expand_graph: bool = True,
        recent_subject: Optional[str] = None,
    ) -> LTMRetrievalResult:
        """Executes project-scoped retrieval with temporal and relational graph expansion."""
        rewritten_q, rewrite_reason = self.rewrite_query(query, active_project_id=project_id, recent_subject=recent_subject)

        result = LTMRetrievalResult(rewritten_query=rewritten_q if rewrite_reason else None)

        # 1. Fetch scoped facts
        all_facts = self.ltm_store.query_durable_facts(tenant_id=tenant_id, project_id=project_id)

        # Extract search tokens
        tokens = [self.resolve_entity(t) for t in re.findall(r"\w+", rewritten_q.lower()) if len(t) > 1]

        matched_fact_ids: Set[str] = set()

        for f in all_facts:
            # Check temporal applicability if as_of_time is provided
            if as_of_time:
                if f.observed_at > as_of_time:
                    continue
                if f.valid_to and f.valid_to < as_of_time:
                    continue

            # Check entity or attribute match
            entity_match = any(t == f.entity_id or t in f.entity_id for t in tokens)
            attr_match = any(t == f.attribute for t in tokens)
            val_match = any(t in str(f.value_json).lower() for t in tokens)

            if entity_match or attr_match or val_match:
                matched_fact_ids.add(f.fact_id)
                result.facts.append(f)
                result.explanations.append(
                    RetrievalExplanation(
                        record_id=f.fact_id,
                        record_type="fact",
                        match_strategy="exact_token_match",
                        confidence=1.0,
                        relation_hops=0,
                        matched_term=f.entity_id if entity_match else f.attribute,
                        temporal_validity=f"as_of={as_of_time}" if as_of_time else "current",
                    )
                )

        # 2. Relational graph expansion
        if expand_graph and matched_fact_ids:
            for fact_id in list(matched_fact_ids):
                dependents = self.relationship_manager.get_dependents(fact_id)
                for dep_id in dependents:
                    if dep_id not in matched_fact_ids:
                        # Find corresponding fact in all_facts
                        dep_facts = [f for f in all_facts if f.fact_id == dep_id]
                        for df in dep_facts:
                            matched_fact_ids.add(df.fact_id)
                            result.facts.append(df)
                            result.explanations.append(
                                RetrievalExplanation(
                                    record_id=df.fact_id,
                                    record_type="fact",
                                    match_strategy="graph_expansion_depends_on",
                                    confidence=0.85,
                                    relation_hops=1,
                                    matched_term=f"dependency_of_{fact_id}",
                                )
                            )

        # 3. Retrieve matching historical episodes
        export_data = self.ltm_store.export_scope(tenant_id=tenant_id, project_id=project_id)
        for ep in export_data.get("episodes", []):
            if any(t in ep["topic"].lower() or t in ep["summary"].lower() for t in tokens):
                result.episodes.append(ep)
                result.explanations.append(
                    RetrievalExplanation(
                        record_id=ep["episode_id"],
                        record_type="episode",
                        match_strategy="lexical_topic_match",
                        confidence=0.9,
                        relation_hops=0,
                        matched_term=ep["topic"],
                    )
                )

        return result
