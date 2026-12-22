import asyncio

import httpx
import pytest

from connectors.http import Reader
from connectors.kalshi import Kalshi

MARKET = {
    "ticker": "ABC-1",
    "event_ticker": "ABC",
    "title": "Example",
    "market_type": "binary",
    "rules_primary": "At least one",
    "rules_secondary": "  In UTC.\n",
    "early_close_condition": "If confirmed",
    "floor_strike": 1,
    "settlement_floor_dollars": "0.1000",
    "status": "finalized",
    "settlement_value_dollars": "0.0000",
    "result": "no",
}
EVENT = {
    "event_ticker": "ABC",
    "series_ticker": "A",
    "settlement_sources": [{"name": "Weather office"}],
}


def run(handler, operation):
    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await operation(Kalshi(Reader(client)))

    return asyncio.run(call())


def test_archived_market_and_both_parent_levels():
    def handle(r):
        if r.url.path.endswith("/v2/markets/ABC-1"):
            return httpx.Response(404)
        if r.url.path.endswith("/historical/markets/ABC-1"):
            return httpx.Response(200, json={"market": MARKET})
        if r.url.path.endswith("/events/ABC"):
            return httpx.Response(200, json={"event": EVENT})
        assert r.url.path.endswith("/series/A")
        return httpx.Response(200, json={"series": {"ticker": "A", "settlement_sources": []}})

    c = run(handle, lambda k: k.get_contract("ABC-1"))
    assert c.events == [EVENT]
    assert c.series["ticker"] == "A"
    assert c.secondary == MARKET["rules_secondary"]
    assert c.terms["floor_strike"] == 1
    assert c.terms["settlement_floor_dollars"] == "0.1000"
    assert c.settlement["settlement_value_dollars"] == "0.0000"
    assert c.clarification_status == "unsupported"
    assert set(c.issues) == {"contract_terms_url", "contract_url"}
    assert "historical" in c.sources["market"].url


def test_wrong_parent_fails_without_losing_market_rules():
    def handle(r):
        if "/markets/" in r.url.path:
            return httpx.Response(200, json={"market": MARKET})
        return httpx.Response(200, json={"event": dict(EVENT, event_ticker="OTHER")})

    c = run(handle, lambda k: k.get_contract("ABC-1"))
    assert "event" in c.issues and not c.events
    assert c.primary == MARKET["rules_primary"]


def test_wrong_market_rejected():
    with pytest.raises(ValueError, match="ticker"):
        run(
            lambda r: httpx.Response(200, json={"market": MARKET}),
            lambda k: k.get_contract("OTHER"),
        )


def test_discovery_cursor():
    def handle(r):
        assert r.url.params["cursor"] == "a/b+"
        assert r.url.params["status"] == "open"
        return httpx.Response(200, json={"events": [dict(EVENT, markets=[MARKET])], "cursor": ""})

    page = run(handle, lambda k: k.discover("a/b+"))
    assert page.next_cursor is None and page.items[0].market_id == "ABC-1"
