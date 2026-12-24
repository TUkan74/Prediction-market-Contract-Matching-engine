"""Explicit network checks for the two public APIs. No trading credentials."""

import asyncio
import os

import httpx
import pytest

from connectors.http import Reader
from connectors.kalshi import Kalshi
from connectors.polymarket import Polymarket

pytestmark = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="set LIVE=1 for public API checks")


def test_kalshi_live():
    async def run():
        async with httpx.AsyncClient(timeout=20) as client:
            api = Kalshi(Reader(client))
            assert (await api.discover()).items
            c = await api.get_contract("KXNHL1PTOTAL-26OCT12OTTNJ-5")
            assert c.primary and c.secondary and c.events and c.series
            assert len(c.documents) == 2 and not c.issues
            assert c.settlement["result"] == "no" and c.settlement["status"] == "finalized"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("ticker", "field"),
    [
        ("KXNBERRECESSQ-Q2-2025", "market.rules_secondary"),
        ("KXDHSFUNDING-26MAR20", "event.product_metadata.important_info.markdown"),
        ("KXNEWDEAL-JAN01", "series.product_metadata.important_info.markdown"),
    ],
)
def test_kalshi_current_notices(ticker, field):
    async def run():
        async with httpx.AsyncClient(timeout=20) as client:
            c = await Kalshi(Reader(client)).get_contract(ticker)
            assert c.clarification_status == "partial"
            assert any(n.source_field == field and n.content for n in c.clarifications), c.issues
            if ticker == "KXNEWDEAL-JAN01":
                assert any(
                    doc.kind.startswith(f"notice/{field}/") and any(doc.pages)
                    for doc in c.documents
                ), c.issues

    asyncio.run(run())


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_polymarket_live(version):
    async def run():
        async with httpx.AsyncClient(timeout=20) as client:
            api = Polymarket(Reader(client), version)
            listing = (await api.discover()).items[0]
            c = await api.get_contract(listing.market_id, event_id=listing.event_id)
            assert c.primary and c.events
            assert c.clarification_status in {"present", "empty"}, c.issues
            if version == "v1":
                resolved = await api.get_contract("516950", event_id="16183")
                assert any(t["winner"] for t in resolved.settlement["tokens"])

    asyncio.run(run())


def test_polymarket_documented_clarification_live():
    async def run():
        async with httpx.AsyncClient(timeout=20) as client:
            reader = Reader(client)
            response = await reader.get("https://gamma-api.polymarket.com/markets/4900727")
            api = Polymarket(reader, response.json()["version"])
            c = await api.get_contract("4900727")
            assert any(n.id == "23029" and n.content for n in c.clarifications), c.issues

    asyncio.run(run())
