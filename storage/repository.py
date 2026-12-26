"""Read committed evidence by immutable identity, without a network client."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, text

from .archive import Archive, validate_digest


@dataclass(frozen=True)
class Fetch:
    metadata: dict[str, Any]
    body: bytes | None


def fetch(engine: Engine, archive: Archive, fetch_id: int) -> Fetch:
    query = text("""
        SELECT f.*, p.recorded_at, p.mode, p.parser_version, p.run_id, e.byte_length
        FROM "fetch" f JOIN publication p USING (batch_id)
        LEFT JOIN evidence_object e ON e.sha256 = f.body_sha256
        WHERE f.fetch_id = :fetch_id
    """)
    with engine.connect() as conn:
        row = conn.execute(query, {"fetch_id": fetch_id}).mappings().one_or_none()
    if row is None:
        raise LookupError(f"Unknown fetch ID {fetch_id}")
    digest = row["body_sha256"]
    body = None if digest is None else archive.read(digest, row["byte_length"])
    return Fetch(dict(row), body)


def read_body(engine: Engine, archive: Archive, digest: str) -> bytes:
    with engine.connect() as conn:
        length = conn.scalar(
            text("SELECT byte_length FROM evidence_object WHERE sha256 = :digest"),
            {"digest": validate_digest(digest)},
        )
    if length is None:
        raise LookupError(f"Unknown evidence digest {digest}")
    return archive.read(digest, length)


def stats(engine: Engine) -> dict[str, int]:
    query = text("""
        SELECT (SELECT last_batch FROM publication_counter) AS last_batch,
               (SELECT count(*) FROM publication) AS publications,
               (SELECT count(*) FROM import_manifest) AS manifests,
               (SELECT count(*) FROM evidence_object) AS bodies,
               count(*) AS fetches, count(DISTINCT url) AS urls
        FROM "fetch"
    """)
    with engine.connect() as conn:
        return dict(conn.execute(query).mappings().one())
