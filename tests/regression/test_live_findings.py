"""Regressions found by LIVE model smoke tests (replayed offline)."""

import asyncio
import logging

import pytest

from agent_memory.core.models import Event
from agent_memory.stm.fact_extractor import StructuredFactExtractor, parse_json_object
from agent_memory.testing.fakes import FakeLLMProvider

BODY = '{"facts": [{"entity": "billing database", "attribute": "engine", "value": "PostgreSQL", ' \
       '"claim_type": "explicit_decision", "is_confirmed": true}]}'


@pytest.mark.parametrize("reply", [
    BODY,
    f"```json\n{BODY}\n```",
    f"Here are the facts:\n```\n{BODY}\n```\nDone.",
    f"<think>maybe {{not this}}</think>\n{BODY}",
])
def test_wrapped_model_replies_are_parsed(reply):
    assert parse_json_object(reply)["facts"][0]["value"] == "PostgreSQL"


def test_fenced_reply_reaches_the_engine_instead_of_the_regex_fallback():
    ev = Event(event_id="e", tenant_id="t", user_id="u", conversation_id="c", ordinal=0, role="user",
               content="We picked PostgreSQL.", created_at="2026-11-27T00:00:00+00:00")
    ex = StructuredFactExtractor(FakeLLMProvider(canned_response=f"```json\n{BODY}\n```"))
    facts = asyncio.run(ex.extract_candidates("t", "u", [ev]))
    assert [(f.entity_id, f.value_json) for f in facts] == [("billing_database", "PostgreSQL")]


def test_unparseable_reply_logs_a_warning(caplog):
    ev = Event(event_id="e", tenant_id="t", user_id="u", conversation_id="c", ordinal=0, role="user",
               content="hello", created_at="2026-11-27T00:00:00+00:00")
    with caplog.at_level(logging.WARNING):
        asyncio.run(StructuredFactExtractor(FakeLLMProvider("not json")).extract_candidates("t", "u", [ev]))
    assert "rule-based fallback" in caplog.text
