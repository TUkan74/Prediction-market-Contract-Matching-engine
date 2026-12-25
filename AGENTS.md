# Project instructions

This repository supports a computer science master's thesis on comparing prediction
market contracts across venues. The central question is whether two contracts have
the same payout conditions given the evidence available at a particular time.
Keep the collection path read-only. Trading, order books and a terminal are outside
the current scope.

## Before changing code

- Check `git status --short --branch` and inspect the relevant code and tests. Preserve
  unrelated work. Stay on the task's feature branch and make small, focused local
  commits that the author can review independently. Push only when requested.
- Read [README.md](README.md) for implemented behavior. Read the
  [Phase 2 proposal](docs/phase-2-storage-and-sync.md) for storage and sync work.
  PostgreSQL, scheduled ingestion, the matching engine and a hosted API are planned.
  Check the repository before assuming a component exists.
- For substantial architecture changes, outline the trade-offs, migration path and
  verification plan first. Keep accepted design changes in `docs/` and update the
  README when commands or public behavior change.

## Architecture and programming

- Target Python 3.11+ on Windows and Linux. Use type hints, `pathlib`, explicit UTF-8
  and project-relative or configured paths. Declare dependencies in `pyproject.toml`.
  Its package list is explicit, so verify a clean install when adding packages.
- Keep exchange-specific URLs, pagination and field mapping in the venue adapters.
  Implement the `Connector` protocol in [connectors/models.py](connectors/models.py).
  Inject `SourceReader` for live and replay input. Keep parsing deterministic.
- Reuse a pooled async HTTP client. Bound concurrency and retries per host, respect
  throttling and keep TLS verification enabled. Treat downloaded text and PDFs as
  untrusted data. Restrict document retrieval to approved origins and paths.
- Keep ingestion and storage callable from ordinary Python. The CLI and future
  Dagster jobs should invoke the same operations. Keep database and scheduler
  dependencies out of venue adapters. Measure throughput before optimizing.
- The future platform uses another language. Preserve versioned JSON contracts,
  string identifiers, outcome order and decimal precision. Prefer additive changes.
  Version breaking changes and test old captures. Keep CLI JSON on stdout and
  diagnostics on stderr. Plan for a read API with OpenAPI over stored snapshots.

## Evidence and historical correctness

- Preserve original rule text, source URL, digest, scope and observation time.
  Keep market, event and series evidence distinct. Treat Kalshi metadata notices
  as partial coverage. A content-derived note ID changes when text changes.
  Track the owning ticker and field across edits. Keep Polymarket V1 and V2
  discovery cursors and outcome mappings separate.
- Distinguish a successful empty lookup from unavailable, unsupported or partial
  evidence. Retain the last good data and expose staleness when refresh fails.
  A missing listing alone cannot establish deletion. Closure alone cannot establish
  settlement. Never infer a payout from a price.
- Keep observed, recorded and venue-supplied times separate in UTC. Preserve unknown
  publication times. Historical reads must use the parent relationships and evidence
  available at the selected cutoff. Keep later settlements out of model inputs.
- For Phase 2, store immutable bodies by SHA-256 on a persistent volume. Use
  PostgreSQL for observations, memberships, revisions and checkpoints. Use versioned
  migrations. Record repeated checks without duplicating rule revisions. A → B → A
  has three successive states, even though only two payloads are distinct.
- Fetch outside database transactions. Publish validated changes and related progress
  atomically. Persist page work before advancing a cursor. Test retries, overlapping
  windows, timestamp ties, crashes and late arrivals. Replay must stay offline and
  leave live checkpoints untouched.
- Keep contract matching separate from collection. Distinguish payout equivalence,
  inverse outcomes and directional implications from statistical dependence.
  Preserve uncertainty and link each result to the evidence versions used.

## Home server

The planned host runs Ubuntu Server 26.04.1 LTS on an i5-10400F (6 cores, 12 threads)
with 16 GB RAM, an RTX 3060 Ti (8 GB VRAM) and a 1 TB NVMe drive.

- Design for a single host. Keep ingestion and tests CPU-capable. Reserve GPU work
  for optional model experiments. Bound worker memory and avoid loading the entire
  archive into RAM. Measure resource use before running concurrent services.
- The root logical volume was last reported as 100 GiB. Verify mounted free space
  and volume allocation before sizing backfills. Budget for PostgreSQL, evidence,
  logs and backups. Test restoration of both the database and referenced files.
- Verify installed services before relying on Docker Compose, PostgreSQL, Dagster,
  NVIDIA drivers or a local model runtime. Keep hostnames, addresses, credentials
  and machine-specific paths in local configuration. Keep secrets, captures,
  database dumps and model weights out of Git.
- Server access is separate from local development. Only deploy, change storage or
  networking, manage power or restart services when the user requests those actions.
  Server sudo requires interactive authentication.

## Verification

Use the project virtual environment. From the repository root with it activated,
install development dependencies when needed and run the offline checks.

```sh
python -m pip install -e ".[dev]"
python -m ruff format --check connectors tests
python -m ruff check connectors tests
python -m pytest -q
```

- Include new packages in lint and formatting checks. Add deterministic tests for
  changed behavior using synthetic responses or small sanitized fixtures. Exercise
  incomplete evidence and failure paths alongside successful requests.
- Use the [opt-in live checks](README.md#verification) for venue integration changes.
  Report live results separately from offline tests. Keep network failures visible.
- Review the staged diff and run `git diff --cached --check` before committing.
  Summarize changes, test results, commit IDs and unresolved limitations.
