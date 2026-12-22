"""Synthetic fixtures covering Gamma clarification scopes and pagination."""

import asyncio

import httpx

from connectors.clarifications import collect_notes
from connectors.http import Reader
from connectors.models import Contract


def collect(handler):
    async def run():
        snapshot = Contract(
            venue="polymarket",
            market_id="41",
            question="?",
            primary="Rules",
            terms={},
            settlement={},
            outcomes=[],
            events=[{"id": "7"}],
            clarification_status="unavailable",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await collect_notes(Reader(client), "https://example.org", snapshot)
        return snapshot

    return asyncio.run(run())


def note(i):
    return {
        "id": i,
        "marketId": 41,
        "eventId": 7,
        "content": f"Update {i}\n",
        "txTimestamp": "2026-01-02T00:00:00Z",
        "clearBook": False,
        "state": "posted",
    }


def test_paginate_deduplicate_and_exclude_siblings():
    def handle(r):
        q = r.url.params
        assert r.url.path == "/market-clarifications"
        if "market_id" in q:
            assert q["market_id"] == "41"
            start = int(q["offset"])
            rows = [note(i) for i in range(start, min(start + 100, 101))]
        else:
            assert q["event_id"] == "7"
            rows = [note(3), dict(note(102), marketId=9), dict(note(103), marketId=None)]
        return httpx.Response(200, json=rows)

    c = collect(handle)
    assert c.clarification_status == "present"
    assert len(c.clarifications) == 102
    assert c.clarifications[-1].scope == "event"
    assert c.clarifications[0].content == "Update 0\n"
    assert c.clarifications[0].clear_book is False
    assert len(c.sources) == 3 and not c.issues


def test_repeated_full_page_and_failure_keep_partial_results():
    def handle(r):
        if "event_id" in r.url.params:
            return httpx.Response(403)
        return httpx.Response(200, json=[note(i) for i in range(100)])

    c = collect(handle)
    assert c.clarification_status == "partial"
    assert len(c.clarifications) == 100
    assert "no progress" in c.issues["clarifications/market"]
    assert "clarifications/event/7" in c.issues


def test_bad_row_does_not_hide_following_note():
    c = collect(lambda r: httpx.Response(200, json=[dict(note(2), content=None), note(3)]))
    assert c.clarification_status == "partial"
    assert [n.id for n in c.clarifications] == ["3"]


def test_failure_never_represents_an_empty_lookup():
    c = collect(lambda r: httpx.Response(403))
    assert c.clarification_status == "unavailable"
    assert len(c.issues) == 2
