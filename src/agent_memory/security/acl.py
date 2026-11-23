"""Scope enforcer: mandatory tenant_id predicate injection at the storage query layer."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class MemoryQuery:
    """A structured query that always carries tenant isolation fields."""
    tenant_id: str
    conversation_id: Optional[str] = None
    scope: str = "agent_private"  # 'agent_private' | 'shared_project' | 'global_read'
    filters: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if not self.tenant_id:
            raise ValueError("tenant_id is required; cannot be empty")


class ScopeEnforcer:
    """
    Enforces tenant isolation at the storage query layer.

    Rules:
    - Every query MUST carry a non-empty tenant_id.
    - agent_private: only memories owned by that (tenant_id, conversation_id) pair.
    - shared_project: memories in the same tenant's project scope, not conversation-scoped.
    - global_read: read-only access to public (tenant_id='_global') memories.
    - Cross-tenant access is ALWAYS rejected regardless of caller claims.
    """

    VALID_SCOPES = {"agent_private", "shared_project", "global_read"}

    def __init__(self, requesting_tenant_id: str) -> None:
        if not requesting_tenant_id:
            raise ValueError("requesting_tenant_id cannot be empty")
        self._tenant_id = requesting_tenant_id

    def validate_and_inject(self, query: MemoryQuery) -> Dict[str, Any]:
        """
        Validates scope and builds a predicate dict to pass to storage.
        Raises PermissionError on cross-tenant attempts or invalid scope.
        """
        if query.tenant_id != self._tenant_id:
            raise PermissionError(
                f"Cross-tenant access denied: "
                f"requester='{self._tenant_id}' target='{query.tenant_id}'"
            )

        if query.scope not in self.VALID_SCOPES:
            raise ValueError(f"Unknown scope '{query.scope}'; valid: {self.VALID_SCOPES}")

        predicates: Dict[str, Any] = {"tenant_id": self._tenant_id}

        if query.scope == "agent_private":
            if not query.conversation_id:
                raise ValueError("agent_private scope requires a conversation_id")
            predicates["conversation_id"] = query.conversation_id

        elif query.scope == "shared_project":
            # No conversation filter — tenant-wide project memories
            pass

        elif query.scope == "global_read":
            predicates["tenant_id"] = "_global"

        if query.filters:
            predicates.update(query.filters)

        return predicates

    def assert_no_cross_tenant_leak(
        self, results: List[Dict[str, Any]], expected_tenant: str
    ) -> None:
        """
        Post-retrieval guard: verifies every returned record belongs to expected_tenant.
        Raises SecurityError if any record leaks a foreign tenant_id.
        """
        for record in results:
            record_tenant = record.get("tenant_id", "")
            if record_tenant != expected_tenant and record_tenant != "_global":
                raise SecurityError(
                    f"Tenant isolation violation: got tenant='{record_tenant}' "
                    f"expected='{expected_tenant}'"
                )


class SecurityError(Exception):
    """Raised when a tenant isolation invariant is violated."""
