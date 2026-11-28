"""HTTP service: authentication, tenant isolation, validation and the memory workflow."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from agent_memory.api.engine import MemoryEngine  # noqa: E402
from agent_memory.server.app import create_app  # noqa: E402
from agent_memory.server.config import ConfigError, Settings, build_engine  # noqa: E402

KEY_A, KEY_B = "a" * 32, "b" * 32


def _auth(key=KEY_A):
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(api_keys={KEY_A: "tenant-a", KEY_B: "tenant-b"}, db_path=str(tmp_path / "m.db"),
                        max_body_bytes=5_000)
    with TestClient(create_app(settings)) as c:
        yield c


def _say(client, text="the billing port is 8443", key=KEY_A, **extra):
    body = {"user_id": "u", "conversation_id": "c1", "role": "user", "content": text, **extra}
    return client.post("/v1/messages", json=body, headers=_auth(key))


def _ask(client, query="what exactly did i say about the port", key=KEY_A, **extra):
    return client.post("/v1/retrieve", json={"user_id": "u", "query": query, **extra}, headers=_auth(key))


def test_health_is_open_and_everything_else_needs_a_valid_key(client):
    assert client.get("/health").json()["status"] == "ok"
    for headers in ({}, _auth("x" * 32), {"Authorization": "Basic abc"}, _auth("")):
        assert client.get("/v1/facts", headers=headers).status_code == 401
    assert client.get("/v1/facts", headers=_auth()).status_code == 200
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_full_workflow(client):
    created = _say(client)
    assert created.status_code == 201
    event_id = created.json()["event_id"]
    assert client.post("/v1/conversations/c1/close", json={"user_id": "u"},
                       headers=_auth()).json()["episodes_created"] == 1
    assert [m["content"] for m in _ask(client).json()["messages"]] == ["the billing port is 8443"]
    fact = {"user_id": "u", "entity": "billing", "attribute": "port", "value": 8443, "source_event_ids": [event_id]}
    assert client.post("/v1/facts", json=fact, headers=_auth()).status_code == 201
    assert [f["value"] for f in client.get("/v1/facts", headers=_auth()).json()["facts"]] == [8443]
    context = client.post("/v1/context", headers=_auth(), json={
        "user_id": "u", "conversation_id": "c2", "query": "what exactly did i say about the port"}).json()
    assert "8443" in str(context["messages"]) and context["used_tokens"] <= context["total_budget"]
    gone = client.delete(f"/v1/messages/{event_id}", params={"user_id": "u"}, headers=_auth())
    assert gone.status_code == 200 and gone.json()["also_removed"]
    assert _ask(client).json()["messages"] == []
    assert client.get("/v1/facts", headers=_auth()).json()["facts"] == []


def test_tenants_cannot_see_or_touch_each_other(client):
    event_id = _say(client).json()["event_id"]
    client.post("/v1/conversations/c1/close", json={"user_id": "u"}, headers=_auth())
    other = _ask(client, key=KEY_B).json()
    assert other["messages"] == [] and other["facts"] == [] and other["episodes"] == []
    assert client.delete(f"/v1/messages/{event_id}", params={"user_id": "u"},
                         headers=_auth(KEY_B)).status_code == 404
    stolen = {"user_id": "u", "entity": "x", "attribute": "y", "value": 1, "source_event_ids": [event_id]}
    assert client.post("/v1/facts", json=stolen, headers=_auth(KEY_B)).status_code == 404
    assert _ask(client).json()["messages"]


def test_requests_cannot_choose_a_tenant_or_write_system_messages(client):
    assert _say(client, tenant_id="tenant-b").status_code == 422
    assert _say(client, role="system").status_code == 422
    assert _say(client, conversation_id="../x y").status_code == 422
    assert _say(client, text="").status_code == 422
    assert _say(client, created_at="yesterday").status_code == 400


def test_projects_are_separated(client):
    assert _say(client, project_id="alpha").status_code == 201
    assert _say(client, text="beta text", project_id="beta").status_code == 403  # conversation belongs to alpha
    assert _ask(client, project_id="beta").json()["messages"] == []


def test_idempotent_retry_and_size_limit(client):
    first = _say(client, idempotency_key="k1").json()
    assert _say(client, idempotency_key="k1").json()["event_id"] == first["event_id"]
    assert _say(client, text="y" * 10_000).status_code == 413

    def chunks():
        for _ in range(100):
            yield b"z" * 200

    assert client.post("/v1/messages", content=chunks(), headers=_auth()).status_code == 413


def test_data_survives_a_restart(tmp_path):
    settings = Settings(api_keys={KEY_A: "tenant-a"}, db_path=str(tmp_path / "m.db"))
    with TestClient(create_app(settings)) as first:
        _say(first)
        first.post("/v1/conversations/c1/close", json={"user_id": "u"}, headers=_auth())
    with TestClient(create_app(settings)) as second:
        assert _ask(second).json()["messages"]


def test_configuration_refuses_unsafe_setups_and_hides_secrets():
    for env in ({}, {"MEMTRELLIS_API_KEYS": "short:t"}, {"MEMTRELLIS_API_KEYS": KEY_A},
                {"MEMTRELLIS_API_KEYS": "{bad"}, {"MEMTRELLIS_API_KEYS": f"{KEY_A}:t", "MEMTRELLIS_MAX_TOKENS": "x"}):
        with pytest.raises(ConfigError) as error:
            Settings.from_env(env)
        assert KEY_A not in str(error.value)
    settings = Settings.from_env({"MEMTRELLIS_API_KEYS": f'{{"{KEY_A}": "t"}}', "MEMTRELLIS_LLM_API_KEY": "sekret"})
    assert settings.api_keys == {KEY_A: "t"} and KEY_A not in repr(settings) and "sekret" not in repr(settings)
    with pytest.raises(ConfigError):
        build_engine(Settings(api_keys={KEY_A: "t"}, db_path=":memory:", llm_base_url="https://x.test"))
    offline = build_engine(Settings(api_keys={KEY_A: "t"}, db_path=":memory:"))
    assert isinstance(offline, MemoryEngine) and offline.auto_facts is None


def test_background_indexing_mode_starts_and_stops_cleanly(tmp_path):
    settings = Settings(api_keys={KEY_A: "tenant-a"}, db_path=str(tmp_path / "m.db"), background=True)
    engine = build_engine(settings)
    with TestClient(create_app(settings, engine)) as c:
        assert engine.auto_episodes.running
        assert _say(c).status_code == 201 and _ask(c).status_code == 200
    assert not engine.auto_episodes.running
