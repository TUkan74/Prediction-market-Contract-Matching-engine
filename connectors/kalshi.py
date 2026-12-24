"""Kalshi event contracts, including those moved to historical storage."""

from urllib.parse import quote

import httpx

from .documents import Documents
from .http import MissingCapture, Response, SourceReader
from .kalshi_notes import collect_kalshi_notes
from .models import Contract, Listing, Page, check_id, required, select

BASE = "https://external-api.kalshi.com/trade-api/v2"
TERMS = """
rules_primary rules_secondary early_close_condition can_close_early floor_strike cap_strike
custom_strike functional_strike strike_type yes_sub_title no_sub_title subtitle market_type
open_time close_time expected_expiration_time latest_expiration_time expiration_time
occurrence_datetime settlement_timer_seconds settlement_bounds_type settlement_bounds
notional_value_dollars settlement_floor_dollars updated_time mve_selected_legs mve_collection_ticker
allowed_leg_misses primary_participant_key is_provisional
"""
SETTLEMENT = "status result settlement_value_dollars settlement_ts expiration_value"


def segment(value: str) -> str:
    if not value.strip() or value in {".", ".."}:
        raise ValueError("Invalid Kalshi ticker")
    return quote(value, safe="")


def listing(market: dict) -> Listing:
    return Listing(
        venue="kalshi",
        market_id=required(market, "ticker"),
        event_id=required(market, "event_ticker"),
        question=required(market, "title"),
    )


class Kalshi:
    def __init__(self, reader: SourceReader):
        self.reader = reader
        self.documents = Documents(reader)

    async def discover(self, cursor: str | None = None, *, closed: bool = False) -> Page:
        params = {
            "status": "closed" if closed else "open",
            "with_nested_markets": "true",
            "limit": 20,
        }
        if cursor:
            params["cursor"] = cursor
        response = await self.reader.get(f"{BASE}/events", params)
        data = response.json()
        rows = []
        for event in data["events"]:
            for market in event["markets"]:
                check_id(market, "event_ticker", required(event, "event_ticker"))
                rows.append(listing(market))
        return Page(items=rows, next_cursor=data.get("cursor") or None, source=response.source)

    async def historical(self, cursor: str | None = None) -> Page:
        params = {"limit": 100, "mve_filter": "exclude"}
        if cursor:
            params["cursor"] = cursor
        response = await self.reader.get(f"{BASE}/historical/markets", params)
        data = response.json()
        return Page(
            items=[listing(m) for m in data["markets"]],
            next_cursor=data.get("cursor") or None,
            source=response.source,
        )

    async def _market(self, ticker: str) -> Response:
        path = f"/markets/{segment(ticker)}"
        try:
            return await self.reader.get(BASE + path)
        except MissingCapture:
            # Only successful responses are archived, so the initial 404 is absent.
            pass
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
        return await self.reader.get(BASE + "/historical" + path)

    async def get_contract(self, market_id: str, *, event_id: str | None = None) -> Contract:
        response = await self._market(market_id)
        market = response.json()["market"]
        check_id(market, "ticker", market_id)
        if event_id is not None:
            check_id(market, "event_ticker", event_id)
        parent = required(market, "event_ticker")
        snapshot = Contract(
            venue="kalshi",
            market_id=market_id,
            question=required(market, "title"),
            primary=market.get("rules_primary"),
            secondary=market.get("rules_secondary"),
            outcomes=["yes", "no"] if market.get("market_type") == "binary" else [],
            terms=select(market, TERMS + " event_ticker"),
            settlement=select(market, SETTLEMENT),
            clarification_status="partial",
            sources={"market": response.source},
        )
        if not (snapshot.primary or "").strip():
            snapshot.issues["primary"] = "Missing primary rules"
        if snapshot.secondary is None:
            snapshot.issues["secondary"] = "Secondary rules field absent"
        if not snapshot.outcomes:
            snapshot.issues["outcomes"] = "Unverified market type"
        if market.get("mve_collection_ticker"):
            snapshot.issues["legs"] = "Component contracts need independent rule checks"
        await self._parents(snapshot, parent)
        collect_kalshi_notes(snapshot)
        await self.documents.attach_notices(snapshot)
        return snapshot

    async def _parents(self, snapshot: Contract, parent: str) -> None:
        try:
            event = await self._parent(snapshot, "event", parent, "event_ticker")
            snapshot.events.append({k: v for k, v in event.items() if k != "markets"})
            series_id = required(event, "series_ticker")
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            snapshot.issues["event"] = str(error)
            return
        try:
            snapshot.series = await self._parent(snapshot, "series", series_id, "ticker")
            for kind in ("contract_terms_url", "contract_url"):
                await self.documents.attach(snapshot, kind)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            snapshot.issues["series"] = str(error)

    async def _parent(self, snapshot: Contract, kind: str, ticker: str, key: str) -> dict:
        endpoint = "events" if kind == "event" else "series"
        response = await self.reader.get(f"{BASE}/{endpoint}/{segment(ticker)}")
        snapshot.sources[kind] = response.source
        data = response.json()[kind]
        if not isinstance(data, dict):
            raise TypeError(f"Invalid {kind} object")
        check_id(data, key, ticker)
        return data
