"""Shared snapshot types. Keep venue-specific terms and finality evidence intact."""

from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

Venue = Literal["kalshi", "polymarket"]


class Source(BaseModel):
    url: str
    observed_at: str
    sha256: str
    status: int


class Listing(BaseModel):
    venue: Venue
    market_id: str
    event_id: str
    question: str
    protocol: str | None = None


class Page(BaseModel):
    items: list[Listing]
    next_cursor: str | None
    source: Source


class Note(BaseModel):
    id: str
    market_id: str | None
    scope: Literal["market", "event", "series"]
    kind: Literal["clarification", "important_info"] = "clarification"
    series_id: str | None = None
    source_field: str | None = None
    state: str | None = None
    question_id: str | None = None
    scheduled_for: str | None = None
    content: str
    posted_at: str | None
    event_id: str | None = None
    tx_hash: str | None = None
    clear_book: bool | None = None


class Document(BaseModel):
    kind: str
    source: Source
    pages: list[str]


class Contract(BaseModel):
    schema_version: Literal["1"] = "1"
    venue: Venue
    market_id: str
    question: str
    protocol: str | None = None
    primary: str | None
    secondary: str | None = None
    outcomes: list[str]
    terms: dict[str, Any]
    events: list[dict[str, Any]] = Field(default_factory=list)
    series: dict[str, Any] | None = None
    documents: list[Document] = Field(default_factory=list)
    clarifications: list[Note] = Field(default_factory=list)
    clarification_status: Literal["unavailable", "unsupported", "empty", "present", "partial"]
    settlement: dict[str, Any]
    sources: dict[str, Source] = Field(default_factory=dict)
    issues: dict[str, str] = Field(default_factory=dict)


class Connector(Protocol):
    async def discover(self, cursor: str | None = None, *, closed: bool = False) -> Page: ...

    async def get_contract(self, market_id: str, *, event_id: str | None = None) -> Contract: ...


def select(data: dict, names: str) -> dict:
    return {name: data[name] for name in names.split() if name in data}


def required(data: dict, name: str) -> str:
    if not isinstance(data, dict):
        raise TypeError(f"Expected an object containing {name}")
    value = data.get(name)
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise ValueError(f"Missing or invalid {name}")
    return str(value)


def check_id(data: dict, name: str, expected: str) -> None:
    if required(data, name) != expected:
        raise ValueError(f"Unexpected {name}, expected {expected}")
