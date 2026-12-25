import pytest

pytest.importorskip("alembic")
pytest.importorskip("psycopg")

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from storage.database import database, upgrade


def test_config(monkeypatch):
    monkeypatch.delenv("STORAGE_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="STORAGE_DATABASE_URL"):
        database()
    with pytest.raises(ValueError, match="PostgreSQL"):
        database("sqlite://")


def test_upgrade_twice(engine):
    upgrade(engine)
    with engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT version_num FROM alembic_version")) == "0001_evidence_storage"
        )
        assert conn.scalar(text("SELECT last_batch FROM publication_counter")) == 0
        assert conn.scalar(text("SHOW timezone")) == "UTC"


def test_constraints(engine):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication (batch_id,run_id,mode,parser_version) VALUES (1,gen_random_uuid(),'live','v1')"
            )
        )
        conn.execute(text("INSERT INTO evidence_object VALUES (repeat('a',64), 1)"))
        conn.execute(text("INSERT INTO import_manifest VALUES (repeat('b',64), 1)"))
        insert = """INSERT INTO "fetch"
            (batch_id,url,observed_at,http_status,error,body_sha256,manifest_sha256,line_ordinal)
            VALUES (1,'https://example.org',now(),"""
        conn.execute(text(insert + "NULL,'timeout',NULL,NULL,NULL)"))
        conn.execute(text(insert + "503,'busy',NULL,NULL,NULL)"))
        success = "200,NULL,repeat('a',64),"
        imported = success + "repeat('b',64),1)"
        conn.execute(text(insert + imported))
        for statement in (
            "INSERT INTO publication_counter VALUES (false,0)",
            "INSERT INTO evidence_object VALUES ('bad',1)",
            "INSERT INTO evidence_object VALUES (repeat('c',64),-1)",
            "INSERT INTO import_manifest VALUES ('bad',1)",
            insert + imported,
            insert + success + "NULL,2)",
            insert + success + "repeat('b',64),NULL)",
            insert + success + "repeat('b',64),0)",
            insert + success + "repeat('d',64),1)",
            insert + "200,NULL,repeat('d',64),NULL,NULL)",
            insert + "200,NULL,NULL,NULL,NULL)",
            insert + "NULL,NULL,repeat('a',64),NULL,NULL)",
            insert + "404,NULL,repeat('a',64),NULL,NULL)",
            insert + "600,'bad',NULL,NULL,NULL)",
            insert + "200,'failed',repeat('a',64),NULL,NULL)",
        ):
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.execute(text(statement))
