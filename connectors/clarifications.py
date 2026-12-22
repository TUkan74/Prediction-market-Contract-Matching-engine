"""Collect every Gamma clarification page for the market and its verified parents."""

import httpx

from .http import SourceReader
from .models import Contract, Note, required

PAGE_SIZE = 100


def optional_id(row: dict, field: str) -> str | None:
    return required(row, field) if row.get(field) is not None else None


def parse_note(row: dict, market: str, parent: str | None) -> Note | None:
    market_id = optional_id(row, "marketId")
    event_id = optional_id(row, "eventId")
    if parent is not None and event_id is not None and event_id != parent:
        raise ValueError("Mismatched event in clarification feed")
    if market_id is not None and market_id != market:
        if parent is not None:
            return None  # The event feed also contains sibling markets.
        raise ValueError("Mismatched market in clarification feed")
    if market_id is None and (parent is None or event_id != parent):
        raise ValueError("Unverified clarification scope")
    return Note(
        id=required(row, "id"),
        scope="market" if market_id else "event",
        market_id=market_id,
        event_id=event_id,
        content=required(row, "content"),
        posted_at=row.get("txTimestamp"),
        state=row.get("state"),
        clear_book=row.get("clearBook"),
        tx_hash=row.get("txHash"),
        question_id=row.get("questionId"),
        scheduled_for=row.get("scheduledFor"),
    )


async def collect_notes(reader: SourceReader, base: str, snapshot: Contract) -> None:
    notes: dict[str, Note] = {}
    parents = [required(event, "id") for event in snapshot.events]
    incomplete = not parents or any(k.split("/")[0] == "event" for k in snapshot.issues)
    checked = False
    for parent in [None, *parents]:
        params = {"event_id": parent} if parent else {"market_id": snapshot.market_id}
        scope = f"event/{parent}" if parent else "market"
        key = f"clarifications/{scope}"
        seen = set()
        offset = 0
        try:
            while True:
                result = await reader.get(
                    f"{base}/market-clarifications",
                    {**params, "limit": PAGE_SIZE, "offset": offset},
                )
                snapshot.sources[f"{key}/{offset}"] = result.source
                rows = result.json(list)
                if len(rows) > PAGE_SIZE:
                    raise ValueError("Clarification page exceeds requested limit")
                before = len(seen)
                for i, row in enumerate(rows):
                    try:
                        seen.add(required(row, "id"))
                        note = parse_note(row, snapshot.market_id, parent)
                        if note is None:
                            continue
                        if note.event_id and note.event_id not in parents:
                            incomplete = True
                            snapshot.issues[f"{key}/{offset + i}"] = (
                                "Unverified parent on market note"
                            )
                        if note.id in notes and notes[note.id] != note:
                            raise ValueError("Conflicting copies of clarification")
                        notes[note.id] = note
                    except (TypeError, ValueError) as error:
                        incomplete = True
                        snapshot.issues[f"{key}/{offset + i}"] = str(error)
                if len(rows) < PAGE_SIZE:
                    checked = True
                    break
                if len(seen) == before:
                    raise ValueError("Clarification pagination made no progress")
                offset += len(rows)
        except (httpx.HTTPError, TypeError, ValueError) as error:
            incomplete = True
            snapshot.issues[key] = str(error)
    snapshot.clarifications = list(notes.values())
    if incomplete:
        snapshot.clarification_status = "partial" if checked or notes else "unavailable"
    else:
        snapshot.clarification_status = "present" if notes else "empty"
