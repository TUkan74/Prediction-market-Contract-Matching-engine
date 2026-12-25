"""Register immutable evidence and ordered fetch publications."""

from alembic import op

revision = "0001_evidence_storage"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE publication_counter (
            singleton boolean PRIMARY KEY CHECK (singleton),
            last_batch bigint NOT NULL CHECK (last_batch >= 0)
        )
    """)
    op.execute("INSERT INTO publication_counter VALUES (true, 0)")
    op.execute("""
        CREATE TABLE publication (
            batch_id bigint PRIMARY KEY CHECK (batch_id > 0),
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            run_id uuid NOT NULL,
            mode text NOT NULL CHECK (mode IN ('import', 'live', 'backfill', 'reprocess')),
            parser_version text NOT NULL CHECK (btrim(parser_version) <> '')
        )
    """)
    op.create_index("publication_recorded", "publication", ["recorded_at", "batch_id"])
    op.execute("""
        CREATE TABLE evidence_object (
            sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            byte_length bigint NOT NULL CHECK (byte_length >= 0),
            stored_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""
        CREATE TABLE import_manifest (
            manifest_sha256 text PRIMARY KEY CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
            record_count bigint NOT NULL CHECK (record_count > 0),
            imported_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""
        CREATE TABLE "fetch" (
            fetch_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            batch_id bigint NOT NULL REFERENCES publication,
            manifest_sha256 text REFERENCES import_manifest,
            line_ordinal bigint CHECK (line_ordinal > 0),
            url text NOT NULL CHECK (btrim(url) <> ''),
            observed_at timestamptz NOT NULL,
            http_status integer CHECK (http_status BETWEEN 100 AND 599),
            body_sha256 text REFERENCES evidence_object,
            error text CHECK (btrim(error) <> ''),
            response_headers jsonb CHECK (jsonb_typeof(response_headers) = 'object'),
            UNIQUE (manifest_sha256, line_ordinal),
            CHECK ((manifest_sha256 IS NULL) = (line_ordinal IS NULL)),
            CHECK (
                (error IS NULL AND http_status IS NOT NULL AND http_status BETWEEN 200 AND 299
                    AND body_sha256 IS NOT NULL)
                OR (error IS NOT NULL AND body_sha256 IS NULL AND manifest_sha256 IS NULL)
            )
        )
    """)
    op.create_index("fetch_by_body", "fetch", ["body_sha256"])
    op.create_index("fetch_by_batch", "fetch", ["batch_id"])


def downgrade() -> None:
    for name in (
        "fetch",
        "import_manifest",
        "evidence_object",
        "publication",
        "publication_counter",
    ):
        op.drop_table(name)
