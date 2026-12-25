"""One frozen Phase 1 sources.jsonl per atomic publication."""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import AnyHttpUrl
from sqlalchemy import Connection, Engine, text

from connectors.models import Source

from .archive import Archive, validate_digest


@dataclass(frozen=True)
class ImportResult:
    manifest_sha256: str
    record_count: int
    added_fetches: int
    batch_id: int


def _stage(directory: Path, archive: Archive) -> tuple[str, list[dict], dict[str, int]]:
    hasher = hashlib.sha256()
    rows = []
    lengths = {}
    manifest = directory / "sources.jsonl"
    with manifest.open("rb") as lines:
        for ordinal, line in enumerate(lines, start=1):
            hasher.update(line)
            try:
                source = Source.model_validate_json(line, strict=True)
                AnyHttpUrl(source.url)  # Validate without rewriting the captured URL.
                if not 200 <= source.status < 300:
                    raise ValueError("Phase 1 requires a successful response")
                observed = datetime.fromisoformat(source.observed_at)
                if observed.tzinfo is None:
                    raise ValueError("Observation time requires a timezone")
                digest = validate_digest(source.sha256)
                if digest not in lengths:
                    path = directory / digest
                    if path.is_symlink() or not path.is_file():
                        raise ValueError(f"Expected a regular capture file for {digest}")
                    with path.open("rb") as body:
                        lengths[digest] = archive.put(body, digest).byte_length
                rows.append(
                    {
                        "line_ordinal": ordinal,
                        "url": source.url,
                        "observed_at": observed.astimezone(UTC),
                        "http_status": source.status,
                        "body_sha256": digest,
                    }
                )
            except (ValueError, OSError, OverflowError) as error:
                raise ValueError(f"{manifest}, line {ordinal}: {error}") from error
    if not rows:
        raise ValueError(f"Empty manifest: {manifest}")
    return hasher.hexdigest(), rows, lengths


def _publish(
    conn: Connection, digest: str, rows: list[dict], lengths: dict[str, int]
) -> ImportResult:
    inserted = conn.scalar(
        text("""
        INSERT INTO import_manifest (manifest_sha256, record_count)
        VALUES (:digest, :count) ON CONFLICT DO NOTHING RETURNING manifest_sha256
    """),
        {"digest": digest, "count": len(rows)},
    )
    if inserted is None:
        batch = conn.execute(
            text("""
            SELECT batch_id FROM "fetch" WHERE manifest_sha256 = :digest AND line_ordinal = 1
        """),
            {"digest": digest},
        ).scalar_one()
        return ImportResult(digest, len(rows), 0, batch)

    # UPDATE locks the singleton until commit. Rollback also rolls back the increment.
    batch = conn.execute(
        text("""
        UPDATE publication_counter SET last_batch = last_batch + 1 RETURNING last_batch
    """)
    ).scalar_one()
    conn.execute(
        text("""
        INSERT INTO publication (batch_id,run_id,mode,parser_version)
        VALUES (:batch, :run, 'import', 'source-v1')
    """),
        {"batch": batch, "run": uuid4()},
    )
    conn.execute(
        text("""
            INSERT INTO evidence_object (sha256, byte_length) VALUES (:digest, :length)
            ON CONFLICT DO NOTHING
        """),
        [{"digest": sha256, "length": size} for sha256, size in lengths.items()],
    )
    registered = conn.execute(
        text("SELECT sha256, byte_length FROM evidence_object WHERE sha256 = ANY(:digests)"),
        {"digests": list(lengths)},
    )
    if dict(registered.all()) != lengths:
        raise ValueError("Conflicting registered evidence lengths")
    conn.execute(
        text("""
        INSERT INTO "fetch" (batch_id, manifest_sha256, line_ordinal, url,
                             observed_at, http_status, body_sha256)
        VALUES (:batch_id,:manifest_sha256,:line_ordinal,:url,:observed_at,:http_status,:body_sha256)
    """).bindparams(batch_id=batch, manifest_sha256=digest),
        rows,
    )
    return ImportResult(digest, len(rows), len(rows), batch)


def import_manifest(engine: Engine, archive: Archive, directory: Path) -> ImportResult:
    digest, rows, lengths = _stage(directory, archive)
    with engine.begin() as conn:
        return _publish(conn, digest, rows, lengths)
