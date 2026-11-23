"""Entity relationship graph and dependency impact engine."""

from typing import Dict, List, Optional, Set

from agent_memory.core.models import Relation


class RelationshipManager:
    """Manages typed directional links between facts and tracks dependency invalidation."""

    def __init__(self) -> None:
        self._relations: Dict[str, Relation] = {}
        # adjacency: from_id -> list of to_ids
        self._out_edges: Dict[str, List[Relation]] = {}
        # reverse adjacency: to_id -> list of from_ids
        self._in_edges: Dict[str, List[Relation]] = {}

    def add_relation(self, relation: Relation) -> None:
        """Adds a directional relation to the in-memory graph."""
        self._relations[relation.relation_id] = relation
        self._out_edges.setdefault(relation.from_id, []).append(relation)
        self._in_edges.setdefault(relation.to_id, []).append(relation)

    def get_dependents(self, fact_id: str) -> List[str]:
        """
        Finds all fact IDs that depend on this fact (i.e. other_fact -[depends_on]-> fact_id).
        Traverses transitive dependencies without infinite cycles.
        """
        dependents: Set[str] = set()
        queue = [fact_id]
        visited: Set[str] = set()

        while queue:
            curr = queue.pop(0)
            if curr in visited:
                continue
            visited.add(curr)

            # Look for incoming 'depends_on' edges pointing to curr
            for rel in self._in_edges.get(curr, []):
                if rel.relation_type == "depends_on" and rel.status == "active":
                    if rel.from_id not in dependents:
                        dependents.add(rel.from_id)
                        queue.append(rel.from_id)

        return list(dependents)

    def get_relations_for(self, entity_or_fact_id: str) -> List[Relation]:
        """Returns all active relations connected to this entity or fact."""
        out_rels = [r for r in self._out_edges.get(entity_or_fact_id, []) if r.status == "active"]
        in_rels = [r for r in self._in_edges.get(entity_or_fact_id, []) if r.status == "active"]
        return list({r.relation_id: r for r in out_rels + in_rels}.values())
