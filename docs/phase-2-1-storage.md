# Phase 2.1 · PostgreSQL and immutable evidence

The storage package records the exact transfer-decoded response for each
successful Phase 1 manifest line. The [Phase 2 design](phase-2-storage-and-sync.md)
describes the later projections, revision history and scheduling work.

## Installation

The pilot targets Python 3.11+ and PostgreSQL 18 on one host. Use a local
filesystem that supports hard links, such as ext4 or NTFS. Keep the staging
directory and final objects on the same volume. Restrict write access to the
archive owner. The publisher assumes controlled directories and frozen inputs.
It detects corruption but cannot protect against a privileged writer.

On Ubuntu, an administrator can install the native packages after approving
the host changes. Check for an existing cluster and role first. This example
uses local peer authentication with a database role matching the OS user.
Run as the application user with interactive sudo access.

```bash
sudo apt update
sudo apt install postgresql-18 postgresql-client-18 python3-venv
pg_lsclusters
sudo -u postgres createuser --no-createdb --no-createrole --no-superuser "$USER"
sudo -u postgres createdb --owner="$USER" contract_pilot
sudo -u postgres createdb --owner="$USER" contract_test
psql -d contract_pilot -c 'SELECT version()'
```

On Windows use an existing PostgreSQL instance, a role with ownership of the
two dedicated databases and the corresponding connection URLs. Use local
credential configuration. Keep secrets, databases, evidence and backups out
of Git. No network configuration changes are required by the importer.

From the checkout on Linux, select an evidence root on a persistent mount.
Check available space before importing. Allow for PostgreSQL, WAL, the capture
copies, staged files, logs and backups. Verify volume allocation separately
before planning a backfill.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,storage]"
export STORAGE_DATABASE_URL=postgresql+psycopg:///contract_pilot
export STORAGE_EVIDENCE_ROOT="$PWD/evidence"
mkdir -p "$STORAGE_EVIDENCE_ROOT"
df -h "$STORAGE_EVIDENCE_ROOT"
python -m alembic upgrade head
python -m storage stats
```

Use the environment variables in [the example](../.env.example). They must be
set in the process environment. On PowerShell set them with `$env:NAME = "value"`.
The equivalent `python -m storage upgrade` also works from an installed wheel
outside the checkout. Both commands apply the bundled Alembic migrations.
Repeat upgrades are safe. The initial downgrade drops the evidence metadata.
Use a backup to recover data.

## Import and retrieval

1. Stop writing to a capture and make a frozen copy of its directory. Keep
   `sources.jsonl` and the adjacent digest files together. Keep the originals
   for provenance. The importer records the manifest digest and line numbers.
   It does not store a separate copy of the manifest text.
2. Run `python -m storage import captures/kalshi` for each copy. A successful
   result includes `manifest_sha256`, `batch_id`, `record_count` and
   `added_fetches`. Retry the exact same input after an interruption.
3. Run `python -m storage stats` and `python -m storage verify`. Find fetch IDs
   in PostgreSQL, for example with this query for the Kalshi acceptance case.

```sql
SELECT fetch_id, batch_id, line_ordinal, observed_at, url, body_sha256
FROM "fetch"
WHERE split_part(url, '?', 1) LIKE '%/markets/KXELONMARS-99'
ORDER BY batch_id, line_ordinal;
```

Use `python -m storage fetch 123` with a returned ID or `python -m storage body`
with the full lowercase digest as its argument. Both return verified bytes
in `body_base64`. A future failed request can have an error and a null body.
Phase 1 captured only successes. Legacy probe pairs still work with
`python -m connectors ... --replay`. Import requires a Phase 1 manifest.

The same operations are available in Python. This example uses the environment
above and retrieves the first line of the imported batch.

```python
from pathlib import Path
from sqlalchemy import text
from storage.archive import Archive
from storage.config import evidence_root
from storage.database import database, upgrade
from storage.importer import import_manifest
from storage.repository import fetch, read_body, stats
from storage.verification import verify

engine = database()
archive = Archive(evidence_root())
upgrade(engine)
result = import_manifest(engine, archive, Path("captures/kalshi"))
with engine.connect() as conn:
    fetch_id = conn.scalar(
        text('SELECT fetch_id FROM "fetch" WHERE batch_id = :batch AND line_ordinal = 1'),
        {"batch": result.batch_id},
    )
record = fetch(engine, archive, fetch_id)
assert record.body == read_body(engine, archive, record.metadata["body_sha256"])
print(stats(engine), verify(engine))
engine.dispose()
```

### Publication guarantees

- The manifest key hashes every byte, including line endings. One-based line
  ordinals preserve duplicates. Appending lines or changing whitespace produces
  a new input and republishes every line. Import frozen captures only.
- Each source must contain an HTTP(S) URL, a successful status, a timezone-aware
  observation time and a lowercase SHA-256 digest. The importer checks each
  distinct capture body on every run. Body writes stream in 1 MiB chunks.
  The pilot holds one manifest's metadata in memory. Individual reads load
  one response and the CLI additionally encodes it in Base64.
- Files are staged, synced, rehashed and linked exclusively into
  `sha256/<first two digits>/<digest>`. The writer checks existing bytes before
  reuse and syncs directory changes on POSIX. Phase 1 uses the same writer
  with its original flat layout. No storage extra is needed for Phase 1.
- A single transaction claims the manifest, increments a locked counter,
  records the publication, registers bodies and inserts every fetch. The
  committed batch orders publications. Fetch IDs can have gaps after rollback.
  Observation times retain the original instant in UTC. Recording times reflect
  ingestion. No venue publication time, settlement or rule change is inferred.
- If an import stops before commit, complete files may remain unreferenced.
  An identical retry verifies and reuses them. An interrupted staging directory
  can also remain. After commit the same manifest returns the original batch
  with zero additions. No live client or checkpoint is involved.

## Verification

Use a separate test database. Each integration test creates and removes a unique
schema there. Without the test URL the PostgreSQL tests skip.

```bash
export STORAGE_TEST_DATABASE_URL=postgresql+psycopg:///contract_test
python -m ruff format --check connectors storage migrations tests
python -m ruff check connectors storage migrations tests
python -m pytest -q
```

Pause imports for a stable reconciliation. `verify` checks registered lengths
and digests one shard at a time, reports missing and corrupt files, identifies
unreferenced objects and flags unexpected paths under staging and sha256.
It never deletes or repairs data. Exit 0 means no findings, 2 means findings
and 1 means an operational error. Check the configured mount and database
before investigating any missing objects. Preserve damaged files for diagnosis
and restore a verified copy in isolation.

For the original Kalshi benchmark, start with an empty database and archive,
import the three directories twice and compare stats after each pass. Expect
54 fetches, 39 URLs, 41 distinct verified bodies, no findings and no new batches
on retry. The query above should return three fetches with two digests.

The original captures passed this benchmark on 2026-12-26 with PostgreSQL
18.7. Re-import added zero fetches or batches. After an isolated restore of
the database dump and evidence files, all 54 fetches matched the original
URLs, observation times, HTTP statuses and response bytes. The two market
payloads for `KXELONMARS-99` differed only in `yes_ask_size_fp` and
`yes_bid_size_fp`.

## Backup and restore drill

Pause the publisher for the full backup. Use matching PostgreSQL client tools,
a new protected backup directory outside the checkout and a separate storage
device for durable backups. The Bash example assumes the local connection
above. Keep the frozen input manifests separately.

```bash
set -e
umask 077
backup=$(mktemp -d "$HOME/contract-backup.XXXXXXXX")
python -m storage verify
python -m storage stats > "$backup/stats.json"
pg_dump -Fc -d contract_pilot -f "$backup/metadata.dump"
cp -a "$STORAGE_EVIDENCE_ROOT" "$backup/evidence"
```

Resume imports after both copies are complete. Restore to a new database
and a fresh directory. Use an administrator for database creation if required.
Use the same application version as the backup for verification.

```bash
set -e
sudo -u postgres createdb --owner="$USER" contract_restore
pg_restore --exit-on-error --no-owner -d contract_restore "$backup/metadata.dump"
restore=$(mktemp -d "$HOME/contract-restore.XXXXXXXX")
cp -a "$backup/evidence" "$restore/evidence"
(
    export STORAGE_DATABASE_URL=postgresql+psycopg:///contract_restore
    export STORAGE_EVIDENCE_ROOT="$restore/evidence"
    python -m storage verify
    python -m storage stats > "$restore/stats.json"
    cmp "$backup/stats.json" "$restore/stats.json"
)
```

Require a clean verification report and identical counts including the last
committed batch. Check a historical fetch against its frozen capture before
considering the restore usable. A metadata dump alone cannot recover the bytes.
