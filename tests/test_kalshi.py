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
    assert c.clarification_status == "partial"
    assert c.clarifications == []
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


def test_dated_market_clarification_survives_parent_failure():
    text = "Other terms.\nClarification 4/15/25 3:00 AM ET: Use quarter.\n"

    def handle(r):
        if "/markets/" in r.url.path:
            return httpx.Response(200, json={"market": dict(MARKET, rules_secondary=text)})
        return httpx.Response(404)

    c = run(handle, lambda k: k.get_contract("ABC-1"))
    assert "event" in c.issues and c.clarification_status == "partial"
    (note,) = c.clarifications
    assert note.kind == "clarification" and note.market_id == "ABC-1"
    assert note.content == c.secondary == text
    assert note.source_field == "market.rules_secondary"
    assert note.posted_at is None and note.id.startswith("derived:")


def test_metadata_preserves_both_scopes_and_distinct_plain_text():
    def handle(r):
        if "/markets/" in r.url.path:
            return httpx.Response(
                200, json={"market": dict(MARKET, rules_secondary="See clarifications.")}
            )
        if "/events/" in r.url.path:
            info = {"id": "event-2025-01-01", "markdown": "Use quarter.", "message": "Use quarter."}
            return httpx.Response(
                200, json={"event": dict(EVENT, product_metadata={"important_info": info})}
            )
        series = {
            "ticker": "A",
            "product_metadata": {
                "important_info": {"markdown": "Use quarter.", "message": "A longer explanation."}
            },
        }
        return httpx.Response(200, json={"series": series})

    c = run(handle, lambda k: k.get_contract("ABC-1"))
    event, series, extra = c.clarifications
    assert event.id == "event-2025-01-01" and event.event_id == "ABC"
    assert series.series_id == "A" and series.scope == "series"
    assert extra.source_field == "series.product_metadata.important_info.message"
    assert extra.content == "A longer explanation." and extra.id.startswith("derived:")
    assert all(n.kind == "important_info" and n.posted_at is None for n in c.clarifications)


def test_unrecognized_notice_format_is_visible():
    def handle(r):
        if "/markets/" in r.url.path:
            return httpx.Response(200, json={"market": MARKET})
        if "/events/" in r.url.path:
            event = dict(EVENT, product_metadata={"important_info": ["unexpected"]})
            return httpx.Response(200, json={"event": event})
        return httpx.Response(404)

    c = run(handle, lambda k: k.get_contract("ABC-1"))
    assert "event.product_metadata.important_info" in c.issues
    assert "series" in c.issues and not c.clarifications
