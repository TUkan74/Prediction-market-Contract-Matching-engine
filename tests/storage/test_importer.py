import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

pytest.importorskip("alembic")
pytest.importorskip("psycopg")

from sqlalchemy import event, text

from storage.importer import import_manifest


def test_import_concurrent_retry(engine, archive, capture):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: import_manifest(engine, archive, capture), range(2)))
    assert sorted(result.added_fetches for result in results) == [0, 4]
    manifest = capture / "sources.jsonl"
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert all(r.batch_id == 1 and r.manifest_sha256 == digest for r in results)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM publication")) == 1
        assert conn.scalar(text("SELECT count(*) FROM evidence_object")) == 2
        rows = conn.execute(
            text('SELECT * FROM "fetch" JOIN publication USING (batch_id) ORDER BY line_ordinal')
        ).all()
    assert [r.line_ordinal for r in rows] == [1, 2, 3, 4]
    assert [archive.read(r.body_sha256) for r in rows] == [b"A", b"A", b"B", b"A"]
    assert all(
        r.observed_at == datetime(2025, 1, 2, 0, 4, 5, 123456, tzinfo=UTC) < r.recorded_at
        for r in rows
    )
    manifest.write_bytes(manifest.read_bytes().replace(b"\r\n", b"\n"))
    assert import_manifest(engine, archive, capture).batch_id == 2


@pytest.mark.parametrize(
    "change",
    [
        {"sha256": "../secret"},
        {"status": 404},
        {"status": "200"},
        {"url": "bad"},
        {"observed_at": "2020-01-01T10:00:00"},
        {"observed_at": "invalid"},
        None,
    ],
)
def test_bad_row_aborts(engine, archive, capture, change):
    manifest = capture / "sources.jsonl"
    row = json.loads(manifest.read_bytes().splitlines()[0])
    with manifest.open("ab") as file:
        file.write(json.dumps(row | change).encode("utf-8") if change else b"\n")
    with pytest.raises(ValueError, match="line 5"):
        import_manifest(engine, archive, capture)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM publication")) == 0


def test_revalidate_inputs_on_retry(engine, archive, capture):
    import_manifest(engine, archive, capture)
    path = capture / hashlib.sha256(b"B").hexdigest()
    path.write_bytes(b"edited")
    with pytest.raises(ValueError, match="Digest mismatch"):
        import_manifest(engine, archive, capture)
    path.unlink()
    with pytest.raises(ValueError, match="line 3"):
        import_manifest(engine, archive, capture)


def test_lost_commit_ack_and_rollback(engine, archive, capture):
    def fail_before_commit(conn):
        raise RuntimeError("interrupted")

    event.listen(engine, "commit", fail_before_commit)
    with pytest.raises(RuntimeError, match="interrupted"):
        import_manifest(engine, archive, capture)
    event.remove(engine, "commit", fail_before_commit)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT last_batch FROM publication_counter")) == 0
        for table in ["publication", "evidence_object", "import_manifest", "fetch"]:
            assert conn.scalar(text(f'SELECT count(*) FROM "{table}"')) == 0
    import_manifest(engine, archive, capture)  # Discard the result as if the caller crashed.
    retry = import_manifest(engine, archive, capture)
    assert retry.batch_id == 1 and retry.added_fetches == 0
