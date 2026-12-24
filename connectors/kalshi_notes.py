"""Extract current Kalshi notices without asserting a complete publication history."""

import hashlib
import re
from typing import Literal

from .models import Contract, Note

# Preserve the entire rule field as evidence. Ordinary secondary rules, including
# references to possible future clarifications, are not themselves a notice.
LABEL = re.compile(
    r"^[ \t]*(?:\*\*)?clarification(?:s)?\b(?=\s*(?:[:(\d*\-]|$))",
    re.IGNORECASE | re.MULTILINE,
)


def _derived_id(field: str, ticker: str, text: str) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    return f"derived:{field}:{ticker}:{digest}"


def _metadata(snapshot: Contract, scope: Literal["event", "series"], data: dict) -> None:
    metadata = data.get("product_metadata")
    field = f"{scope}.product_metadata.important_info"
    if metadata is None:
        return
    if not isinstance(metadata, dict):
        snapshot.issues[field] = "Unexpected product metadata format"
        return
    info = metadata.get("important_info")
    if info is None:
        return
    if not isinstance(info, dict):
        snapshot.issues[field] = "Unexpected notice format"
        return
    ticker = data["event_ticker" if scope == "event" else "ticker"]
    seen = set()
    for key in ("markdown", "message"):
        text = info.get(key)
        if text is None:
            continue
        if not isinstance(text, str):
            snapshot.issues[f"{field}.{key}"] = "Expected notice text"
            continue
        if not text.strip() or text in seen:
            continue
        seen.add(text)
        origin = f"{field}.{key}"
        snapshot.clarifications.append(
            Note(
                id=str(info.get("id") or _derived_id(origin, ticker, text)),
                kind="important_info",
                scope=scope,
                market_id=None,
                event_id=ticker if scope == "event" else None,
                series_id=ticker if scope == "series" else None,
                source_field=origin,
                content=text,
                posted_at=None,
            )
        )
    if not seen and info:
        snapshot.issues[field] = "Notice has no usable text"


def collect_kalshi_notes(snapshot: Contract) -> None:
    # The API exposes current fields, with no verified history or posting timestamps.
    snapshot.clarification_status = "partial"
    for name, text in (("primary", snapshot.primary), ("secondary", snapshot.secondary)):
        if text and LABEL.search(text):
            field = f"market.rules_{name}"
            snapshot.clarifications.append(
                Note(
                    id=_derived_id(field, snapshot.market_id, text),
                    scope="market",
                    market_id=snapshot.market_id,
                    source_field=field,
                    content=text,
                    posted_at=None,
                )
            )
    for event in snapshot.events:
        _metadata(snapshot, "event", event)
    if snapshot.series:
        _metadata(snapshot, "series", snapshot.series)
