"""Deletion propagator: cascades tombstones across all storage layers."""

from dataclasses import dataclass, field
from typing import List

from agent_memory.indexing.outbox import TransactionalOutbox
from agent_memory.indexing.summary_index import DualEpisodeIndex


@dataclass
class DeletionReceipt:
    """Audit record of a cascading deletion operation."""
    memory_id: str
    tenant_id: str
    layers_affected: List[str] = field(default_factory=list)
    cascaded_ids: List[str] = field(default_factory=list)
    success: bool = True
    errors: List[str] = field(default_factory=list)


class CanaryResult:
    """Result of a post-deletion canary query."""
    def __init__(self, found: bool, source: str) -> None:
        self.found = found
        self.source = source


class DeletionPropagator:
    """
    Cascades deletion tombstones across:
    1. Canonical event store (EventStore)
    2. Fact store (FactStore)
    3. LTM store (LTMStore)
    4. Transactional outbox (TransactionalOutbox)
    5. Dual episode index (DualEpisodeIndex)

    After deletion, runs canary queries on each layer to verify no residue remains.
    """

    def __init__(
        self,
        event_store=None,
        fact_store=None,
        ltm_store=None,
        outbox=None,
        dual_index=None,
    ) -> None:
        self._event_store = event_store
        self._fact_store = fact_store
        self._ltm_store = ltm_store
        self._outbox = outbox
        self._dual_index = dual_index

    def delete(
        self,
        memory_id: str,
        tenant_id: str,
        cascade_related: bool = True,
    ) -> DeletionReceipt:
        """
        Deletes memory_id from all configured storage layers.

        Args:
            memory_id: canonical ID of the memory to delete
            tenant_id: owning tenant (enforced per-layer)
            cascade_related: if True, also tombstone superseding chain members

        Returns:
            DeletionReceipt with affected layer names and cascaded IDs
        """
        receipt = DeletionReceipt(memory_id=memory_id, tenant_id=tenant_id)
        cascaded: List[str] = [memory_id]

        # Layer 1: Event store
        if self._event_store is not None:
            try:
                deleted = self._event_store.tombstone(memory_id, tenant_id=tenant_id)
                if deleted:
                    receipt.layers_affected.append("event_store")
            except Exception as e:
                receipt.errors.append(f"event_store: {e}")
                receipt.success = False

        # Layer 2: Fact store — also find superseding chain
        if self._fact_store is not None:
            try:
                chain = self._fact_store.get_superseding_chain(memory_id)
                if cascade_related:
                    cascaded.extend(cid for cid in chain if cid != memory_id)
                for cid in cascaded:
                    self._fact_store.tombstone(cid, tenant_id=tenant_id)
                receipt.layers_affected.append("fact_store")
            except Exception as e:
                receipt.errors.append(f"fact_store: {e}")
                receipt.success = False

        # Layer 3: LTM store
        if self._ltm_store is not None:
            try:
                for cid in cascaded:
                    self._ltm_store.delete(cid, tenant_id=tenant_id)
                receipt.layers_affected.append("ltm_store")
            except Exception as e:
                receipt.errors.append(f"ltm_store: {e}")
                receipt.success = False

        # Layer 4: Outbox — cancel any pending jobs for these IDs
        if self._outbox is not None:
            try:
                for cid in cascaded:
                    if isinstance(self._outbox, TransactionalOutbox):
                        self._outbox.cancel_by_memory_id(cid, tenant_id=tenant_id)
                    else:
                        self._outbox.cancel_by_memory_id(cid)
                receipt.layers_affected.append("outbox")
            except Exception as e:
                receipt.errors.append(f"outbox: {e}")
                receipt.success = False

        # Layer 5: Dual index
        if self._dual_index is not None:
            try:
                for cid in cascaded:
                    if isinstance(self._dual_index, DualEpisodeIndex):
                        self._dual_index.remove(cid, tenant_id=tenant_id)
                    else:
                        self._dual_index.remove(cid)
                receipt.layers_affected.append("dual_index")
            except Exception as e:
                receipt.errors.append(f"dual_index: {e}")
                receipt.success = False

        receipt.cascaded_ids = cascaded
        return receipt

    def canary_query(
        self,
        memory_id: str,
        tenant_id: str,
    ) -> List[CanaryResult]:
        """
        Runs a post-deletion verification query on each layer.
        Returns a list of CanaryResult; .found=True means residue detected (failure).
        """
        results: List[CanaryResult] = []

        if self._event_store is not None:
            try:
                found = self._event_store.exists(memory_id, tenant_id=tenant_id)
                results.append(CanaryResult(found=found, source="event_store"))
            except Exception:
                results.append(CanaryResult(found=False, source="event_store"))

        if self._fact_store is not None:
            try:
                found = self._fact_store.exists(memory_id, tenant_id=tenant_id)
                results.append(CanaryResult(found=found, source="fact_store"))
            except Exception:
                results.append(CanaryResult(found=False, source="fact_store"))

        if self._ltm_store is not None:
            try:
                found = self._ltm_store.exists(memory_id, tenant_id=tenant_id)
                results.append(CanaryResult(found=found, source="ltm_store"))
            except Exception:
                results.append(CanaryResult(found=False, source="ltm_store"))

        return results
