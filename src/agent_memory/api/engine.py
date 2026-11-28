"""High-level public MemoryEngine API implementing Level 1 to Level 3 capabilities."""

import dataclasses
import uuid
from typing import Any, Dict, List, Optional, Tuple, Union

from agent_memory.api.session import MemorySession
from agent_memory.consolidation.facts import FactReconciler, FactReconciliationOp
from agent_memory.core.budget import ContextManifest, TokenBudgetConfig
from agent_memory.core.clock import SystemClock
from agent_memory.core.models import Episode, Event, Fact
from agent_memory.core.phrases import RoutingPhrases
from agent_memory.core.protocols import Clock, EmbeddingProvider, LLMProvider, TokenCounter
from agent_memory.core.text import HeuristicTokenCounter, tokenize
from agent_memory.indexing.summary_index import FOLLOW_UP_SEEDS, DualEpisodeIndex
from agent_memory.retrieval.context_builder import UnifiedSTMContextBuilder
from agent_memory.retrieval.planner import RetrievalPlanner
from agent_memory.security.injection_guard import PromptInjectionGuard
from agent_memory.security.pii_redactor import PIIRedactor
from agent_memory.security.redacting_providers import RedactingEmbeddings, RedactingLLM
from agent_memory.stm.auto_episodes import AutoEpisodeIndexer
from agent_memory.stm.auto_facts import AutoFactExtractor
from agent_memory.stm.fact_extractor import FactCandidate, StructuredFactExtractor
from agent_memory.stm.fact_router import FactIndexingRouter
from agent_memory.stm.retrieval_router import STMRetrievalRouter
from agent_memory.stm.summarizer import EpisodeSummarizer
from agent_memory.storage.episode_store import SQLiteEpisodeStore
from agent_memory.storage.fact_store import SQLiteFactStore
from agent_memory.storage.sqlite_store import SQLiteEventStore
from agent_memory.testing.fakes import FakeLLMProvider


class MemoryEngine:
    """Primary orchestrator for agent memory lifecycle, retrieval routing, and context building."""

    def __init__(
        self,
        db_path: str = ":memory:",
        level: int = 3,
        budget_config: Optional[TokenBudgetConfig] = None,
        clock: Optional[Clock] = None,
        token_counter: Optional[TokenCounter] = None,
        embedding_provider: Optional[EmbeddingProvider] = None,
        llm_provider: Optional[LLMProvider] = None,
        phrases: Optional[RoutingPhrases] = None,
        auto_episodes: Optional[bool] = None,
        episode_token_threshold: int = 600,
        query_planner: str = "auto",
        top_k: int = 3,
        exact_k: int = 10,
        exact_episodes: int = 5,
        user_message_bonus: float = 0.05,
        multi_step: Union[int, str] = 0,
        block_injections: bool = False,
        redact_pii: Optional[str] = None,
        redactor: Optional[PIIRedactor] = None,
        guard: Optional[PromptInjectionGuard] = None,
        auto_facts: Optional[bool] = None,
        fact_roles: Tuple[str, ...] = ("user",),
        fact_batch_tokens: int = 1500,
    ) -> None:
        if redact_pii not in (None, "prompt", "ingest"):
            raise ValueError("redact_pii must be None, 'prompt' or 'ingest'")
        # "prompt": originals are stored, redacted before reaching any model. "ingest": never stored at all.
        self.redact_pii = redact_pii
        self.redactor: Optional[PIIRedactor] = None
        if redact_pii:
            self.redactor = active = redactor or PIIRedactor()
            llm_provider = RedactingLLM(llm_provider, active) if llm_provider else None
            embedding_provider = RedactingEmbeddings(embedding_provider, active) if embedding_provider else None
        self.level = level
        self.clock = clock or SystemClock()
        self.token_counter = token_counter or HeuristicTokenCounter()
        self.budget_config = budget_config or TokenBudgetConfig()
        self.embedding_provider = embedding_provider  # optional: None -> lexical-only search

        # Storage components
        self.event_store = SQLiteEventStore(db_path=db_path)
        self.fact_store = SQLiteFactStore(db_path=db_path)
        self.episode_store = SQLiteEpisodeStore(db_path=db_path)
        self.dual_index = DualEpisodeIndex(embedding_provider=self.embedding_provider, store=self.episode_store)

        # Routers & processors
        self.fact_router = FactIndexingRouter(phrases=phrases)
        self.fact_reconciler = FactReconciler()
        self.fact_extractor = StructuredFactExtractor(llm_provider=llm_provider or FakeLLMProvider())
        self.retrieval_router = STMRetrievalRouter(phrases=phrases)
        if isinstance(multi_step, str) and multi_step != "auto":
            raise ValueError('multi_step must be a number or "auto"')
        if multi_step == "auto" and (llm_provider is None or query_planner == "rules"):
            raise ValueError('multi_step="auto" needs an llm_provider and a planner that may ask it')
        self.planner = RetrievalPlanner(self.retrieval_router, llm_provider, mode=query_planner,
                                        detect_links=multi_step == "auto")
        self.top_k = top_k
        # exact-text retrieval: how many messages, from how many episodes, and the preference for user messages
        self.exact_k = exact_k
        self.exact_episodes = exact_episodes
        self.user_message_bonus = user_message_bonus
        self.multi_step = multi_step  # extra search rounds for questions that need linked facts (exact text)
        self.unified_context_builder = UnifiedSTMContextBuilder(
            token_counter=self.token_counter,
            budget_config=self.budget_config,
            guard=guard or PromptInjectionGuard(block_on_threat=block_injections),
            redactor=self.redactor,
        )

        # Episodes (L2+) are created automatically; with no llm_provider the summary is the source text.
        self.auto_episodes: Optional[AutoEpisodeIndexer] = None
        if level >= 2 if auto_episodes is None else auto_episodes:
            self.auto_episodes = AutoEpisodeIndexer(
                event_store=self.event_store,
                dual_index=self.dual_index,
                token_counter=self.token_counter,
                clock=self.clock,
                summarizer=EpisodeSummarizer(llm_provider) if llm_provider else None,
                token_threshold=episode_token_threshold,
            )

        # Facts (L3+) are extracted automatically when a model is configured (it spends tokens).
        self.auto_facts: Optional[AutoFactExtractor] = None
        if (llm_provider is not None and level >= 3) if auto_facts is None else auto_facts:
            if llm_provider is None:
                raise ValueError("auto_facts needs an llm_provider")
            self.auto_facts = AutoFactExtractor(
                event_store=self.event_store,
                fact_store=self.fact_store,
                extractor=self.fact_extractor,
                router=self.fact_router,
                token_counter=self.token_counter,
                commit=self._commit_extracted,
                batch_tokens=fact_batch_tokens,
                roles=fact_roles,
            )

    def ingest(
        self,
        tenant_id: str,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        project_id: Optional[str] = None,
        task_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        created_at: Optional[str] = None,
    ) -> Event:
        """Ingests a conversational turn, indexes raw event, and triggers fact evaluation."""
        self._require_tenant(tenant_id)
        if self.redact_pii == "ingest" and self.redactor:
            content = self.redactor.redact(content).redacted_text
            metadata = self.redactor.redact_dict(metadata) if metadata else metadata
        now_str = created_at or self.clock.now_utc().isoformat()  # pass created_at when importing history
        uid = uuid.uuid4().hex[:10]
        event_id = f"evt_{tenant_id}_{conversation_id}_{idempotency_key or uid}"
        temp_event = Event(
            event_id=event_id,
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            project_id=project_id,
            task_id=task_id,
            ordinal=-1,  # auto-computed
            role=role,
            content=content,
            idempotency_key=idempotency_key,
            created_at=now_str,
            metadata=metadata or {},
        )
        committed_event = self.event_store.append_event(temp_event)
        self.dual_index.index_raw_event(committed_event)
        if self.auto_facts:
            self.auto_facts.note(tenant_id, conversation_id)
        if self.auto_episodes:
            self.auto_episodes.note(tenant_id, conversation_id)
        return committed_event

    def start_background_indexing(self) -> None:
        """
        Summarizes and embeds episodes as messages arrive, so searches do not wait for it. Call from
        async code; ingest on the same event-loop thread. Searches see an episode once it is finished
        (exact-text retrieval still finds new messages by their words in the meantime).
        """
        if not self.auto_episodes:
            raise RuntimeError("background indexing needs automatic episodes (level >= 2 or auto_episodes=True)")
        if self.auto_facts:
            self.auto_episodes.after_flush = self.auto_facts.flush
        self.auto_episodes.start()

    async def wait_until_indexed(self) -> None:
        if self.auto_episodes:
            await self.auto_episodes.wait_idle()

    async def stop_background_indexing(self) -> None:
        """Finishes pending work, then stops the background task."""
        if self.auto_episodes:
            await self.auto_episodes.stop()

    async def close_episodes(
        self, tenant_id: str, conversation_id: Optional[str] = None, topic: Optional[str] = None
    ) -> List[Episode]:
        """Summarizes and indexes everything still pending, e.g. at the end of a session."""
        if self.auto_facts:
            await self.auto_facts.flush(tenant_id, conversation_id)
        if not self.auto_episodes:
            return []
        return await self.auto_episodes.flush(tenant_id, conversation_id, force=True, topic=topic)

    def _commit_extracted(self, tenant_id: str, user_id: str, candidate: FactCandidate,
                          project_id: Optional[str], conversation_id: str) -> Fact:
        return self.commit_fact_candidate(tenant_id, user_id, candidate, project_id=project_id,
                                          conversation_id=conversation_id)

    async def extract_facts(self, tenant_id: str, conversation_id: Optional[str] = None) -> List[Fact]:
        """Extracts facts from all pending turns now (also happens automatically before facts are read)."""
        self._require_tenant(tenant_id)
        return await self.auto_facts.flush(tenant_id, conversation_id) if self.auto_facts else []

    def session(self, tenant_id: str, user_id: str, project_id: Optional[str] = None) -> MemorySession:
        """A handle locked to one tenant (and project) to hand to request handlers or agents."""
        return MemorySession(self, tenant_id, user_id, project_id=project_id)

    @staticmethod
    def _require_tenant(tenant_id: str) -> None:
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required")

    def commit_fact_candidate(
        self,
        tenant_id: str,
        user_id: str,
        candidate: FactCandidate,
        project_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ) -> Fact:
        """Reconciles and commits a structured fact candidate."""
        self._require_tenant(tenant_id)
        if self.redact_pii == "ingest" and self.redactor:
            candidate = dataclasses.replace(candidate, value_json=self.redactor.redact_dict(candidate.value_json))
        active = self.fact_store.get_active_facts(tenant_id, project_id=project_id)
        now_str = self.clock.now_utc().isoformat()
        res = self.fact_reconciler.reconcile_candidate(
            candidate=candidate,
            existing_facts=active,
            tenant_id=tenant_id,
            user_id=user_id,
            observed_at=now_str,
            project_id=project_id,
            conversation_id=conversation_id,
        )
        if res.operation in (FactReconciliationOp.ADD, FactReconciliationOp.SUPERSEDE, FactReconciliationOp.REVIEW):
            fact = self._with_free_revision(res.fact, res.operation)
            self.fact_store.commit_fact(fact)
            return fact
        return res.fact

    def _with_free_revision(self, fact: Fact, op: FactReconciliationOp) -> Fact:
        """
        The reconciler only sees ACTIVE facts, but candidate / needs_review / superseded rows also
        occupy (entity, attribute, revision) slots and fact IDs. Re-number so the commit can never
        collide; a re-asserted candidate supersedes the earlier candidate instead of crashing.
        """
        latest = self.fact_store.get_latest_revision(fact.tenant_id, fact.entity_id, fact.attribute)
        if latest is None or latest.revision < fact.revision:
            return fact
        rev = latest.revision + 1
        stem = f"fact_{fact.entity_id}_{fact.attribute}"
        fact_id = f"{stem}_cand{rev}" if op == FactReconciliationOp.REVIEW else f"{stem}_v{rev}"
        supersedes = fact.supersedes_id
        if op == FactReconciliationOp.ADD and latest.lifecycle == "candidate":
            supersedes = latest.fact_id
        return dataclasses.replace(fact, fact_id=fact_id, revision=rev, supersedes_id=supersedes)

    async def retrieve(
        self,
        tenant_id: str,
        query: str,
        project_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Plans which sources the query needs, then retrieves them:
        current facts; and either episode summaries, or (for exact answers) the original messages behind
        the top episodes, returned as `fallback_events` in conversation order.
        """
        self._require_tenant(tenant_id)
        plan = await self.planner.plan(query)

        facts: List[Fact] = []
        episodes: List[Episode] = []
        exact_events: List[Event] = []
        source_episode_ids: List[str] = []

        if plan.facts:
            if self.auto_facts and not (self.auto_episodes and self.auto_episodes.running):
                await self.auto_facts.flush(tenant_id)  # read-your-writes without a background worker
            facts = self.fact_store.get_active_facts(tenant_id, project_id=project_id)

        if plan.summaries or plan.exact:
            if self.auto_episodes and not self.auto_episodes.running:
                await self.auto_episodes.flush(tenant_id)  # no background indexer: index before searching
            wanted = self.exact_episodes if plan.exact else self.top_k
            scored = await self.dual_index.search_episodes(tenant_id, query, k=wanted)
            found = [ep for ep, _ in scored if not project_id or ep.project_id in (None, project_id)]
            if plan.exact:
                source_episode_ids = [ep.episode_id for ep in found]
                steps = int(plan.linked) if self.multi_step == "auto" else int(self.multi_step)
                exact_events = await self._exact_events(tenant_id, query, found, project_id, steps)
            else:
                episodes = found

        return {
            "branch": plan.branch,
            "depth": plan.depth,
            "rationale": plan.rationale,
            "decided_by": plan.decided_by,
            "facts": facts,
            "episodes": episodes,
            "fallback_events": exact_events,
            "linked": plan.linked,
            "source_episode_ids": source_episode_ids,
        }

    async def _exact_events(
        self, tenant_id: str, query: str, episodes: List[Episode], project_id: Optional[str], steps: int = 0
    ) -> List[Event]:
        """Original messages: those behind the matched episodes, plus word matches not yet in any episode."""
        candidates: Dict[str, Event] = {}
        for ep in episodes:
            for evidence in ep.claim_evidence:
                event = self.event_store.get_event(tenant_id, evidence.get("event_id", ""))
                if event:  # deleted events are never returned
                    candidates[event.event_id] = event
        # skip very short words; two-character terms are meaningful in unspaced scripts
        tokens = [t for t in dict.fromkeys(tokenize(query)) if len(t) > 3 or (len(t) > 1 and not t.isascii())]
        for event in self.event_store.search_text(tenant_id, tokens):
            candidates.setdefault(event.event_id, event)

        def in_scope() -> List[Event]:
            pool = [e for e in candidates.values() if not project_id or e.project_id in (None, project_id)]
            return sorted(pool, key=lambda e: (e.created_at, e.conversation_id, e.ordinal))

        if steps > 0:  # linked facts may sit in episodes the question alone does not reach
            seeds = await self.dual_index.rank_events(tenant_id, query, in_scope(), FOLLOW_UP_SEEDS,
                                                      user_bonus=self.user_message_bonus)
            for follow_up in self.dual_index.follow_up_queries(query, seeds):
                for ep, _ in await self.dual_index.search_episodes(tenant_id, follow_up, k=self.exact_episodes):
                    for evidence in ep.claim_evidence:
                        event = self.event_store.get_event(tenant_id, evidence.get("event_id", ""))
                        if event:
                            candidates.setdefault(event.event_id, event)
        pool = in_scope()
        best = await self.dual_index.rank_events(tenant_id, query, pool, self.exact_k,
                                                 user_bonus=self.user_message_bonus, steps=steps)
        keep = {e.event_id for e in best}
        return [e for e in pool if e.event_id in keep]

    async def build_context(
        self,
        tenant_id: str,
        conversation_id: str,
        query: Optional[str] = None,
        system_instruction: Optional[str] = None,
        mandatory_constraints: Optional[List[str]] = None,
        project_id: Optional[str] = None,
    ) -> Tuple[List[Dict[str, str]], ContextManifest]:
        """Compiles an audited, token-bounded context for the LLM using routed retrieval."""
        self._require_tenant(tenant_id)
        recent_events = self.event_store.recent_events(tenant_id, conversation_id)

        retrieval = (
            await self.retrieve(tenant_id, query, project_id=project_id)
            if query
            else {"facts": [], "episodes": [], "fallback_events": []}
        )

        return self.unified_context_builder.build_prompt_context(
            recent_events=recent_events,
            active_facts=retrieval["facts"],
            episodes=retrieval["episodes"],
            fallback_events=retrieval["fallback_events"],
            system_instruction=system_instruction,
            mandatory_constraints=mandatory_constraints,
        )

    def close(self) -> None:
        if self.auto_episodes:
            self.auto_episodes.cancel()
        self.event_store.close()
        self.fact_store.close()
        self.episode_store.close()
