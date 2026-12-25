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
