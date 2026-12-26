import base64
import hashlib
import json
from io import BytesIO

import httpx
import pytest

pytest.importorskip("alembic")
pytest.importorskip("psycopg")

from sqlalchemy import text

from storage import __main__ as cli
from storage.importer import import_manifest
from storage.repository import fetch, read_body, stats
from storage.verification import verify


def test_read_offline(engine, archive, capture, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected network client")

    monkeypatch.setattr(httpx, "AsyncClient", offline)
    monkeypatch.setattr(httpx, "Client", offline)
    import_manifest(engine, archive, capture)
    assert stats(engine) == {
        "last_batch": 1,
        "publications": 1,
        "manifests": 1,
        "bodies": 2,
        "fetches": 4,
        "urls": 2,
    }
    assert [fetch(engine, archive, i).body for i in [1, 3, 4]] == [b"A", b"B", b"A"]
    assert read_body(engine, archive, hashlib.sha256(b"B").hexdigest()) == b"B"
    with pytest.raises(LookupError):
        fetch(engine, archive, 99)
    with pytest.raises(LookupError):
        read_body(engine, archive, "0" * 64)
    assert verify(engine, archive).ok


def test_failure_record(engine, archive):
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO publication (batch_id,run_id,mode,parser_version)
            VALUES (1,gen_random_uuid(),'live','v1')
        """)
        )
        conn.execute(
            text("""
            INSERT INTO "fetch" (batch_id,url,observed_at,error)
            VALUES (1,'https://example.org/',now(),'timeout')
        """)
        )
    result = fetch(engine, archive, 1)
    assert result.body is None and result.metadata["error"] == "timeout"


def test_reconciliation(engine, archive, capture):
    import_manifest(engine, archive, capture)
    first, second = [hashlib.sha256(body).hexdigest() for body in (b"A", b"B")]
    archive.path(first).unlink()
    archive.path(second).write_bytes(b"C")
    orphan = archive.put(BytesIO(b"orphan"))
    (archive.root / "staging" / "interrupted").touch()
    report = verify(engine, archive)
    assert not report.ok and report.verified == 0
    assert report.missing == [first]
    assert report.orphans == [orphan.sha256]
    assert report.unexpected == ["staging/interrupted"]
    assert list(report.corrupt) == [second]
    with pytest.raises(ValueError, match="Digest mismatch"):
        fetch(engine, archive, 3)
    with pytest.raises(ValueError, match="Digest mismatch"):
        read_body(engine, archive, second)
    assert archive.read(orphan.sha256) == b"orphan"


def test_cli(engine, archive, capture, capsys, monkeypatch):
    monkeypatch.setattr(cli, "database", lambda: engine)
    monkeypatch.setenv("STORAGE_EVIDENCE_ROOT", str(archive.root))

    def run(*args, code=0):
        assert cli.main(list(args)) == code
        output = capsys.readouterr()
        assert not output.err
        return json.loads(output.out)

    assert run("upgrade")["upgraded"]
    assert run("import", str(capture))["added_fetches"] == 4
    assert run("import", str(capture))["added_fetches"] == 0
    assert run("stats")["fetches"] == 4
    assert run("verify")["verified"] == 2
    result = run("fetch", "1")
    assert result["observed_at"] == "2025-01-02T00:04:05.123456+00:00"
    digest = result["body_sha256"]
    assert result["body_base64"] == run("body", digest)["body_base64"]
    assert base64.b64decode(result["body_base64"]) == b"A"
    archive.path(digest).write_bytes(b"")
    assert digest in run("verify", code=2)["corrupt"]
    assert cli.main(["fetch", "1"]) == 1
    output = capsys.readouterr()
    assert "Length mismatch" in output.err and not output.out
