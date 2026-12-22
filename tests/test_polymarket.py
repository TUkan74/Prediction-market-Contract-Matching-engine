import asyncio
import json

import httpx
import pytest

from connectors.http import Reader
from connectors.polymarket import Polymarket

CONDITION = "0x" + "1" * 64
MARKET = {
    "id": "41",
    "question": "Will it rain?",
    "description": "At least 1 mm.\n",
    "closed": True,
    "conditionId": CONDITION,
    "version": "v1",
    "outcomes": '["Yes","No"]',
    "clobTokenIds": '["101","102"]',
}
EVENT = {"id": "7", "description": "Event terms", "markets": [MARKET]}


def run(routes, operation, version="v1"):
    routes.setdefault("/market-clarifications", [])

    def serve(r):
        handler = routes[r.url.path]
        if callable(handler):
            return handler(r)
        return httpx.Response(200, json=handler)

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            return await operation(Polymarket(Reader(client), version))

    return asyncio.run(call())


def test_v1_parent_lookup_and_native_settlement():
    def lookup(r):
        assert r.url.params["closed"] == "any" and r.url.params["id"] == "41"
        return httpx.Response(200, json={"markets": [{"id": "41", "events": [{"id": "7"}]}]})

    routes = {
        "/markets/41": MARKET,
        "/markets/keyset": lookup,
        "/events/7": EVENT,
        "/markets/" + CONDITION: {
            "condition_id": CONDITION,
            "closed": True,
            "tokens": [
                {"token_id": "101", "outcome": "Yes", "winner": False},
                {"token_id": "102", "outcome": "No", "winner": True},
            ],
        },
    }
    c = run(routes, lambda p: p.get_contract("41"))
    assert c.events[0]["description"] == "Event terms"
    assert c.primary == MARKET["description"]
    assert c.settlement["tokens"][1]["winner"]
    assert not c.issues
    assert c.clarification_status == "empty"


def test_v2_named_outcomes_and_missing_parent():
    market = dict(MARKET, version="v2", outcomes='["A","B"]', positionIds=["202", "203"])
    routes = {"/markets/41": market, "/events/7": dict(EVENT, markets=[])}
    c = run(routes, lambda p: p.get_contract("41", event_id="7"), "v2")
    assert c.terms["positionIds"] == ["202", "203"]
    assert c.outcomes == ["A", "B"]
    assert not c.events and "event/7" in c.issues
    assert c.clarification_status == "partial"
    assert "tokens" not in c.settlement


def test_missing_tokens_keeps_rules():
    routes = {"/markets/41": dict(MARKET, closed=False, clobTokenIds=None), "/events/7": EVENT}
    c = run(routes, lambda p: p.get_contract("41", event_id="7"))
    assert "outcomes" in c.issues and c.primary == MARKET["description"]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_open_event_keeps_closed_children(version):
    def page(r):
        assert r.url.params["version"] == version
        assert r.url.params["after_cursor"] == "x%+"
        data = {
            "events": [dict(EVENT, markets=[dict(MARKET, version=version)])],
            "next_cursor": "b",
        }
        return httpx.Response(200, content=json.dumps(data))

    result = run({"/events/keyset": page}, lambda p: p.discover("x%+"), version)
    assert result.items[0].event_id == "7" and result.next_cursor == "b"


def test_missing_first_event_keeps_other_parent_and_flags_conflicting_payout():
    routes = {
        "/markets/41": dict(MARKET, events=[{"id": 6}, {"id": 7}]),
        "/events/6": lambda r: httpx.Response(404),
        "/events/7": EVENT,
        "/markets/" + CONDITION: {
            "condition_id": CONDITION,
            "tokens": [
                {"token_id": "101", "outcome": "No", "winner": True},
                {"token_id": "102", "outcome": "Yes", "winner": False},
            ],
        },
    }
    c = run(routes, lambda p: p.get_contract("41"))
    assert c.events[0]["id"] == "7"
    assert "event/6" in c.issues and c.clarification_status == "partial"
    assert "settlement" in c.issues and "tokens" not in c.settlement
