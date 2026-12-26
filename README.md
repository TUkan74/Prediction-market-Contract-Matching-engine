# Prediction market contract connectors

[Phase 2 proposal · Database design, incremental sync and historical reconstruction](docs/phase-2-storage-and-sync.md)

Phase 1 collects public contract rules and resolution evidence from Kalshi and Polymarket. No credentials, orders, price feeds, database or scheduler are needed. Both adapters share a [snapshot format](connectors/models.py) and a pooled async HTTP reader. Use one connector instance per collection run so cached documents are refreshed on the next run.

## Quick start

Python 3.11+ in PowerShell, from the repository root.

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -e ".[dev]"
& $py -m pytest -q
& $py -m connectors kalshi discover
& $py -m connectors kalshi discover --historical
& $py -m connectors polymarket-v1 discover
& $py -m connectors polymarket-v2 discover --closed
```

Discovery returns one page of IDs and questions. Supply `--cursor` with the returned `next_cursor` and the same venue and filters to continue. An open event may include closed markets. For rules, select an item and pass its market ID and parent event ID to `get`. Kalshi also accepts a ticker alone.

```powershell
& $py -m connectors kalshi --archive captures --output captures/nhl.json get KXNHL1PTOTAL-26OCT12OTTNJ-5
& $py -m connectors polymarket-v1 --archive captures get 516950 --event-id 16183
& $py -m connectors polymarket-v2 get 7484945 --event-id 1485889 --strict
```

Output is UTF-8 JSON. Diagnostics go to stderr. Choose a new filename for each `--output` to avoid overwriting an earlier observation. Without `--archive`, only the snapshot is returned. With it, each successful HTTP response is saved after transfer decoding under its SHA-256 digest, alongside a `sources.jsonl` observation log. Raw files include any incidental data returned by the venue. Keep them out of Git.

A failed market request exits 1. An enrichment failure preserves available rules and records the problem in `issues`. For `get`, `--strict` writes that snapshot and exits 2 if there are issues or incomplete clarification coverage. A successful strict check describes the supported lookups. It cannot certify that a venue has published every rule or that the outcome is final.

## Offline replay

If a TLS error mentions a DNS walled garden, the network may be filtering the venue.
Keep certificate checks enabled. To work with existing observations, replace
`--archive` with `--replay` and give the directory containing `sources.jsonl` or
the original feasibility probe's `*.request.json` and `*.body` pairs.

```powershell
& $py -m connectors kalshi --replay captures get KXNHL1PTOTAL-26OCT12OTTNJ-5
& $py -m connectors polymarket-v1 --replay captures discover
```

Replay makes no network requests. It keeps original observation times, matches URL and
query parameters, and verifies recorded hashes. Older probe files have only byte counts,
so replay computes their hashes locally. Use a separate directory for each run. If a
request occurs more than once in a manifest, the last entry wins. An uncaptured request
fails or appears in `issues` for optional evidence. Live mode never substitutes saved data.

## Optional evidence storage

Phase 2.1 imports frozen Phase 1 capture directories into PostgreSQL and a
SHA-256 file archive. Each line gets its own fetch ID, even when the URL,
timestamp and body repeat. Imports and historical reads work offline.

Follow the [setup and recovery guide](docs/phase-2-1-storage.md) to create a
database and choose a persistent evidence directory. With the virtual environment
active, these examples use Bash and local PostgreSQL authentication.

```bash
python -m pip install -e ".[dev,storage]"
export STORAGE_DATABASE_URL=postgresql+psycopg:///contract_pilot
export STORAGE_EVIDENCE_ROOT="$PWD/evidence"
python -m storage upgrade
python -m storage import captures/kalshi
python -m storage stats
python -m storage verify
python -m storage fetch 1
python -m storage body "$digest"  # Set digest to a returned body_sha256 first
```

Replace the example ID and digest with values from your database. Both read
commands verify the bytes and return JSON with a Base64 body. The importer
preserves the original capture. An identical manifest adds zero records on retry.
Pause imports during verification. Exit 2 indicates integrity findings and exit 1
indicates an operational failure. Historical rule projections come in Phase 2.2.

## What to inspect

| Field | Meaning |
| --- | --- |
| `primary`, `secondary` | Exact published rule strings, including whitespace |
| `terms`, `events`, `series` | Native parameters, outcome identifiers, parent rules and resolution references |
| `documents` | Kalshi document type, content hash, source URL and text per PDF page |
| `clarifications` | Scoped notes and notices. Inspect `kind`, `scope` and `source_field` before using them |
| `settlement` | Observed venue state and any reported payout evidence. A closed market alone establishes no winner |
| `sources`, `issues` | Retrieval time, URL, status and digest for each successful response, plus incomplete lookups |

### Kalshi

[Market details](https://docs.kalshi.com/api-reference/market/get-market.md) fall back to [historical storage](https://docs.kalshi.com/getting_started/historical_data.md) on HTTP 404. The connector follows the event to its [series](https://docs.kalshi.com/api-reference/market/get-series.md) and extracts both the terms and certification PDFs from `assets.kalshi.com`. It keeps source references without crawling third-party sites. Blank pages or failed downloads require review. Extraction does not perform OCR or guarantee the layout of tables. The current document may differ from the document in effect when an old market traded.

Kalshi describes [Additional Details](https://help.kalshi.com/en/articles/13823824-additional-details) on market pages. We can capture current evidence at three levels.

| Scope | Public response | Example |
| --- | --- | --- |
| Market | Explicit clarification headings in `rules_primary` or `rules_secondary`. The note retains the entire field | [Which quarter determines a recession](https://external-api.kalshi.com/trade-api/v2/markets/KXNBERRECESSQ-Q2-2025) |
| Event | [Event metadata](https://docs.kalshi.com/api-reference/events/get-event.md) under `product_metadata.important_info` | [DHS funding notice](https://external-api.kalshi.com/trade-api/v2/events/KXDHSFUNDING) |
| Series | The same nested field in the series response | [Trade deal examples](https://external-api.kalshi.com/trade-api/v2/series/KXNEWDEAL) and [NYC temperature data revisions](https://external-api.kalshi.com/trade-api/v2/series/KXHIGHNY) |

`kind=clarification` identifies an explicit rule heading. `kind=important_info` covers broader guidance, including settlement warnings and amendment links. The metadata subfields are observed in public responses and may change. The adapter retains distinct Markdown and plain-text variants, including repeated messages across scopes. The original objects remain in `events` and `series`. Use the source field, scope ticker and ID together. IDs starting with `derived:` are generated locally when no native ID exists. Kalshi posting times remain null. Dates in prose and IDs do not establish when the API published a notice.

Linked PDFs appear under `documents` with a `notice/` prefix. In addition to Kalshi's asset host, the adapter accepts the Kalshi public document bucket at the observed clarification and regulatory notice paths. It skips unrelated hosts and records rejected PDF links in `issues`.

**Coverage is partial.** No independent history of edits or removals was verified in the [public schema](https://docs.kalshi.com/openapi.yaml). An empty list means no notice was extracted. Keep the underlying rules available for review. A current series notice may postdate an archived market, and the same notice can appear at multiple scopes. Kalshi snapshots continue to exit 2 with `--strict`.

```powershell
& $py -m connectors kalshi get KXNBERRECESSQ-Q2-2025 | ConvertFrom-Json |
    Select-Object -ExpandProperty clarifications | Format-List scope,kind,source_field,content
```

### Polymarket

Use separate V1 and V2 [discovery](https://docs.polymarket.com/market-data/discover-markets.md) cursors. The adapter verifies the market's parent before collecting that event's [clarifications](https://docs.polymarket.com/market-data/market-details.md#market-clarifications). If an ID-only lookup lacks parent information, supply the discovery event ID. The adapter queries both market and event filters, reads pages of up to 100 notes, excludes siblings and deduplicates IDs. Event-only notes remain separate in scope. Review native state, scheduled time and posting time before treating any note as effective.

| `clarification_status` | Meaning |
| --- | --- |
| `present` | All requested pages checked and relevant notes found |
| `empty` | All requested pages checked and no relevant notes returned |
| `partial` | Current Kalshi fields only, or an incomplete Gamma lookup |
| `unavailable` | No successful clarification lookup or usable notes |
| `unsupported` | No verified venue interface for independent notes |

V1 closed markets also request native CLOB winner flags by condition ID. The connector checks outcome mappings and retains conflicts as issues. V2 stores native resolution status and position IDs. V2 payout normalization and exceptional payouts are outside this release.

## Use from Python

```python
import asyncio
from pathlib import Path
import httpx
from connectors.http import Reader
from connectors.kalshi import Kalshi
from connectors.polymarket import Polymarket

async def main():
    async with httpx.AsyncClient(timeout=20) as client:
        reader = Reader(client, Path("captures"))
        for venue in (Kalshi(reader), Polymarket(reader, "v1"), Polymarket(reader, "v2")):
            page = await venue.discover()
            if page.items:
                item = page.items[0]
                snapshot = await venue.get_contract(item.market_id, event_id=item.event_id)
                print(snapshot.market_id, snapshot.clarification_status, snapshot.issues)

asyncio.run(main())
```

Generate the JSON schema with `Contract.model_json_schema()` from `connectors.models`. Native terms and settlement fields are venue-specific. The future platform can consume serialized snapshots independently of Python.

## Verification

For PostgreSQL tests, install the storage extra and set `STORAGE_TEST_DATABASE_URL` to a separate test database as described in the [guide](docs/phase-2-1-storage.md#verification).

The default tests are offline and use synthetic cases, including nonempty and paginated clarifications. The live checks issue public GETs, including [Polymarket's documented clarification example](https://docs.polymarket.com/market-data/market-details.md#market-clarifications). External network errors are test failures.

```powershell
$env:LIVE = "1"
try { & $py -m pytest -q tests/test_live.py } finally { Remove-Item Env:LIVE }
.\.venv\Scripts\ruff.exe check connectors storage migrations tests
```

The HTTP reader bounds response bodies to 32 MiB, retries selected transient failures and stops on redirects. Limit concurrent calls externally for bulk use. Durable checkpoints, cross-run revision history, scheduling and a hosted read API belong to later phases.
