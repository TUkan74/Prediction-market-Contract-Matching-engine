"""Polymarket Gamma discovery and contract metadata."""

import json
import re
from typing import Literal

import httpx

from .clarifications import collect_notes
from .http import SourceReader
from .models import Contract, Listing, Page, check_id, required, select

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
TERMS = """
conditionId questionID requestId onchainEventId resolutionMechanism fallbackResolutionType
resolutionSource endDate startDate gameStartTime updatedAt groupItemTitle groupItemThreshold
negRisk negRiskMarketID negRiskRequestID negRiskOther instrumentKind instrumentIndex
"""
EVENT = """
id title slug description resolutionSource startDate endDate updatedAt eventMetadata
negRisk negRiskAugmented negRiskMarketID negRiskRequestID
"""
SETTLEMENT = (
    "closed closedTime resolutionStatus umaResolutionStatus umaResolutionStatuses resolvedBy"
)


def identifier(value: str) -> str:
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Expected a numeric Gamma ID")
    return value


def strings(value) -> list[str]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list) or not all(isinstance(s, str) and s.strip() for s in value):
        raise ValueError("Expected an array of non-empty strings")
    return value


class Polymarket:
    def __init__(self, reader: SourceReader, version: Literal["v1", "v2"] = "v1"):
        if version not in {"v1", "v2"}:
            raise ValueError("Unsupported protocol")
        self.reader = reader
        self.version = version

    async def discover(self, cursor: str | None = None, *, closed: bool = False) -> Page:
        params = {"closed": str(closed).lower(), "version": self.version, "limit": 20}
        if cursor:
            params["after_cursor"] = cursor
        response = await self.reader.get(f"{GAMMA}/events/keyset", params)
        data = response.json()
        rows = []
        for event in data["events"]:
            for market in event["markets"]:
                version = market.get("version") or event.get("version")
                if version != self.version:
                    raise ValueError("Unexpected protocol in event listing")
                rows.append(
                    Listing(
                        venue="polymarket",
                        market_id=required(market, "id"),
                        event_id=required(event, "id"),
                        protocol=version,
                        question=required(market, "question"),
                    )
                )
        return Page(items=rows, next_cursor=data.get("next_cursor") or None, source=response.source)

    async def get_contract(self, market_id: str, *, event_id: str | None = None) -> Contract:
        response = await self.reader.get(f"{GAMMA}/markets/{identifier(market_id)}")
        market = response.json()
        check_id(market, "id", market_id)
        check_id(market, "version", self.version)
        snapshot = Contract(
            venue="polymarket",
            market_id=market_id,
            protocol=self.version,
            question=required(market, "question"),
            primary=market.get("description"),
            outcomes=[],
            terms=select(market, TERMS),
            settlement=select(market, SETTLEMENT),
            clarification_status="unavailable",
            sources={"market": response.source},
        )
        if not (snapshot.primary or "").strip():
            snapshot.issues["primary"] = "Missing market description"
        try:
            snapshot.outcomes = strings(market.get("outcomes"))
            key = "positionIds" if self.version == "v2" else "clobTokenIds"
            tokens = strings(market.get(key))
            if (
                not tokens
                or len(tokens) != len(snapshot.outcomes)
                or len(set(tokens)) != len(tokens)
            ):
                raise ValueError("Outcome and token mapping incomplete")
            snapshot.terms[key] = tokens
        except ValueError as error:
            snapshot.issues["outcomes"] = str(error)

        try:
            await self._parents(snapshot, market, event_id)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            snapshot.issues["event"] = str(error)
        await collect_notes(self.reader, GAMMA, snapshot)
        if self.version == "v1" and market.get("closed"):
            try:
                await self._winner_flags(snapshot)
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
                snapshot.issues["settlement"] = str(error)
        return snapshot

    async def _parents(self, snapshot: Contract, market: dict, event_id: str | None) -> None:
        parents = market.get("events") or []
        if not parents and event_id is None:
            # The single-market endpoint sometimes omits the parent event.
            filters = {"id": snapshot.market_id, "version": self.version, "closed": "any"}
            result = await self.reader.get(f"{GAMMA}/markets/keyset", filters)
            snapshot.sources["parent_lookup"] = result.source
            rows = result.json()["markets"]
            if len(rows) != 1:
                raise ValueError("Expected one matching market")
            check_id(rows[0], "id", snapshot.market_id)
            parents = rows[0].get("events") or []
        ids = {identifier(required(e, "id")) for e in parents}
        if event_id is not None:
            ids.add(identifier(event_id))
        if not ids:
            raise ValueError("No parent event found. Supply the discovery event ID.")
        for parent in sorted(ids):
            try:
                response = await self.reader.get(f"{GAMMA}/events/{parent}")
                snapshot.sources[f"event/{parent}"] = response.source
                event = response.json()
                check_id(event, "id", parent)
                if not any(required(m, "id") == snapshot.market_id for m in event["markets"]):
                    raise ValueError("Market absent from parent event")
                snapshot.events.append({**select(event, EVENT), "id": parent})
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
                snapshot.issues[f"event/{parent}"] = str(error)

    async def _winner_flags(self, snapshot: Contract) -> None:
        condition = required(snapshot.terms, "conditionId")
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", condition):
            raise ValueError("Invalid condition ID")
        result = await self.reader.get(f"{CLOB}/markets/{condition}")
        snapshot.sources["clob"] = result.source
        market = result.json()
        check_id(market, "condition_id", condition)
        tokens = market["tokens"]
        if (
            not isinstance(tokens, list)
            or not tokens
            or not all(isinstance(t, dict) and isinstance(t.get("winner"), bool) for t in tokens)
        ):
            raise ValueError("Missing native winner flags")
        flags = {required(t, "token_id"): required(t, "outcome") for t in tokens}
        ids = snapshot.terms.get("clobTokenIds")
        if len(flags) != len(tokens) or (
            ids and flags != dict(zip(ids, snapshot.outcomes, strict=True))
        ):
            raise ValueError("CLOB and Gamma token mappings disagree")
        snapshot.settlement["tokens"] = [select(t, "token_id outcome winner") for t in tokens]
        snapshot.settlement["clob_closed"] = market.get("closed")
        snapshot.terms["clob_description"] = market.get("description")
