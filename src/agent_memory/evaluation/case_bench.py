"""MemoryCaseBench: First-party synthetic benchmark fixtures for deterministic memory evaluation."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class CaseFixture:
    case_id: str
    scenario: str
    category: str
    setup_facts: List[Dict[str, Any]]
    setup_relations: List[Dict[str, Any]]
    query: str
    as_of_time: Optional[str]
    expected_fact_ids: List[str]
    expected_value: Any


MEMORY_CASE_BENCH_FIXTURES = [
    CaseFixture(
        case_id="TIME-01",
        scenario="Historical as-of query returns older fact revision instead of current state",
        category="temporal",
        setup_facts=[
            {
                "fact_id": "fact_db_v1",
                "entity_id": "database",
                "attribute": "engine",
                "value_json": "sqlite",
                "revision": 1,
                "observed_at": "2026-11-20T10:00:00Z",
                "lifecycle": "superseded",
            },
            {
                "fact_id": "fact_db_v2",
                "entity_id": "database",
                "attribute": "engine",
                "value_json": "postgres",
                "revision": 2,
                "observed_at": "2026-11-22T10:00:00Z",
                "lifecycle": "active_durable",
            },
        ],
        setup_relations=[],
        query="what database were we using?",
        as_of_time="2026-11-21T00:00:00Z",
        expected_fact_ids=["fact_db_v1"],
        expected_value="sqlite",
    ),
    CaseFixture(
        case_id="REL-01",
        scenario="Graph expansion recalls dependent settings when querying primary service",
        category="relational",
        setup_facts=[
            {
                "fact_id": "fact_auth_svc",
                "entity_id": "auth_service",
                "attribute": "status",
                "value_json": "enabled",
                "revision": 1,
                "observed_at": "2026-11-23T10:00:00Z",
                "lifecycle": "active_durable",
            },
            {
                "fact_id": "fact_jwt_ttl",
                "entity_id": "jwt_token",
                "attribute": "ttl",
                "value_json": 3600,
                "revision": 1,
                "observed_at": "2026-11-23T10:00:00Z",
                "lifecycle": "active_durable",
            },
        ],
        setup_relations=[
            {
                "relation_id": "rel_jwt_auth",
                "from_id": "fact_jwt_ttl",
                "to_id": "fact_auth_svc",
                "relation_type": "depends_on",
            }
        ],
        query="tell me about auth_service",
        as_of_time=None,
        expected_fact_ids=["fact_auth_svc", "fact_jwt_ttl"],
        expected_value="enabled",
    ),
    CaseFixture(
        case_id="MS-01",
        scenario="Multi-session recall retrieves durable project facts from earlier conversation",
        category="multi_session",
        setup_facts=[
            {
                "fact_id": "fact_ms_port",
                "entity_id": "api_gateway",
                "attribute": "port",
                "value_json": 9000,
                "revision": 1,
                "observed_at": "2026-11-23T10:00:00Z",
                "lifecycle": "active_durable",
            }
        ],
        setup_relations=[],
        query="what port is api_gateway listening on?",
        as_of_time=None,
        expected_fact_ids=["fact_ms_port"],
        expected_value=9000,
    ),
]
