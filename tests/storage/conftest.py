import os
from uuid import uuid4

import pytest


@pytest.fixture
def engine():
    """Only create and drop a fresh private schema in the explicit test DB."""
    url = os.getenv("STORAGE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set STORAGE_TEST_DATABASE_URL to run PostgreSQL tests")

    from sqlalchemy import event
    from sqlalchemy.schema import CreateSchema, DropSchema

    from storage.database import database, upgrade

    db = database(url)
    schema = f"test_{uuid4().hex}"

    @event.listens_for(db, "connect")
    def isolate(connection, _):
        connection.execute(f"SET search_path TO {schema}")
        connection.commit()

    with db.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        upgrade(db)
        yield db
    finally:
        with db.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        db.dispose()


@pytest.fixture
def archive(tmp_path):
    from storage.archive import Archive

    return Archive(tmp_path / "store")


@pytest.fixture
def capture(tmp_path):
    import hashlib

    from connectors.models import Source

    directory = tmp_path / "capture"
    directory.mkdir()
    with (directory / "sources.jsonl").open("wb") as file:
        for url, body in [("x", b"A"), ("y", b"A"), ("x", b"B"), ("x", b"A")]:
            digest = hashlib.sha256(body).hexdigest()
            (directory / digest).write_bytes(body)
            source = Source(
                url=f"https://example.org/{url}",
                sha256=digest,
                status=200,
                observed_at="2025-01-02T03:04:05.123456+03:00",
            )
            file.write(source.model_dump_json().encode("utf-8") + b"\r\n")
    return directory
