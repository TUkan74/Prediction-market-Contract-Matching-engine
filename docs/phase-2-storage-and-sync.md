# Phase 2 · Contract history and incremental sync

**Status** — [Phase 2.1](phase-2-1-storage.md) implements PostgreSQL evidence storage and offline imports. Historical projections, sync and recurring jobs remain proposed.

The test for this phase is whether we can pick a market and a past decision time, reconstruct the rule text, notices and PDFs available to our system then, and show exactly what changed afterwards. A later correction must leave the earlier answer reproducible.

## Recommended design

Use **PostgreSQL** for identities, revisions, source references and sync progress. Keep exact response bodies and PDFs in the existing SHA-256 archive on a persistent volume. Use ordinary Python functions for collection and ingestion. [Dagster schedules](https://docs.dagster.io/guides/automate/schedules) can call the same functions after the CLI has passed recovery tests.

Start with one database and one publisher for the pilot. Network fetches can run concurrently. A short database transaction serializes publication so a reader can pin a consistent snapshot. The later platform can read versioned JSON through an API without knowing Python, Dagster or the venue cursors.

```mermaid
flowchart LR
    V[Venue responses] --> A[Immutable archive]
    A --> P[Parse and validate]
    P --> O[Source observations and coverage]
    O --> R[Changed components only]
    R --> H[Current and historical views]
    O --> H
    H --> E[Frozen thesis export]
    H --> F[Future platform API]
```

### A change that matters

Consider two illustrative NYC temperature markets under one Kalshi series.

| Time in UTC | Observation | Result visible to a researcher |
| --- | --- | --- |
| 09:00 | Both markets refer to series notice A | Two market definitions share one notice revision |
| 09:05 | A quote changes | Record the successful check. No rule change |
| 09:10 | The series request fails | Retain A with its last successful check and show the failed refresh |
| 09:15 | The series now displays B, which describes a different data correction policy | Store B once. Both linked markets now resolve to B in the current view |
| 09:20 | The notice reverts to A | Record a third transition. Reuse A's content |

A query at 09:12 must show A and the refresh failure. We cannot claim when B first appeared between successful polls. An amendment discovered later can describe an earlier effective date without changing what the system knew at 09:12. A published notice is evidence to review. Its legal applicability to a particular contract may still be uncertain.

## What to store

Keep three different times. Use UTC `timestamptz` and retain the original venue values.

- **Observed** means when we received the individual response. Each contributing source can have a different observation time.
- **Recorded** means when the validated observation entered our database. A monotonically published `batch_id` breaks ties and provides an exact export boundary.
- **Venue time** means any explicitly supplied update, posting, scheduled or effective time, stored in separate nullable fields. Never derive a posting time from an ID or use an update timestamp as an effective date.

For each real decision, save the highest committed batch visible at the start of the read and use that boundary throughout. A wall-clock query is an approximation near a commit. Importing an old capture today preserves its original observation time and records today's import separately. A retrospective reconstruction from older captures must be explicitly labeled. Keep final settlement labels separate from pre-decision inputs.

### Logical tables

These are proposed keys and responsibilities. Use typed columns for identity, joins, timestamps and status. Retain venue-specific data in versioned JSONB payloads.

| Table | Key and contents |
| --- | --- |
| `entity` | Internal ID, unique `(venue, scope, native_id)`. Scopes are market, event and series. Keep IDs as text and protocol as an attribute. Flag conflicting identities |
| `membership` | Child ID, parent ID, start batch, nullable end batch, source observation. Support multiple event parents and historical changes in membership |
| `publication` | Ordered batch ID, recorded time, run ID, mode, parser and projection versions. Modes distinguish live ingestion, backfill, import and reprocessing |
| `fetch` | Attempt ID, run, partition, request identity, time, status or error, relevant headers, nullable body digest and byte length. One row per actual request, including failures |
| `observation` | Unique ingestion key, batch, entity, checked field or collection, coverage, issues and venue times. Record successful unchanged checks and failed checks |
| `observation_source` | Observation ID, fetch ID and locator such as a JSON Pointer or PDF page. Supports many entities per page and many pages per check |
| `component` | Unique `(entity_id, kind, slot)`. Kinds are definition, notice, document and settlement. A slot identifies one independently changing piece of evidence |
| `content` | Unique `(projection_version, digest)`, canonical payload and optional archived document digest. Reuse identical content across transitions |
| `revision` | Component ID, batch, observation ID, content ID, presence state and predecessor. Append only on a transition. Unique `(component_id, batch_id)` with one accepted state per component per batch |
| `sync_state` | One row per stream and filter set. Completed boundary, active window, cursor, lease owner and expiry, fencing token, last success and error |
| `work_item` | Durable pending refresh, target, reason, deduplication key, attempt count, lease and next eligible time. A newer request arriving during a fetch must remain pending |

Add indexes on `revision(component_id, batch_id DESC)`, `observation(entity_id, check_kind, batch_id DESC)`, active memberships in both directions and due work. Enforce one active edge per child and parent. Keep a separate index on `publication(recorded_at, batch_id)`. Avoid indexing every JSON field.

### Component identity and change detection

| Component | Stable slot | Change policy |
| --- | --- | --- |
| Definition | One per market, event or series | Include exact rule text, question, ordered outcomes and identifiers, strike, windows, early-close conditions, payout parameters, parent context and settlement source references |
| Polymarket note | Owning scope and native clarification ID | Same ID with changed text, state, scope information or posting evidence creates a revision. Merge matching observations of a market note returned by both market and event queries |
| Kalshi notice | Owning ticker and source field, including Markdown versus message | Keep native IDs as evidence. Current `derived:` IDs contain a text hash and must never serve as stable identity. A field change records a slot transition without asserting that two notices are the same publication |
| Document | Owning scope and document role, or notice slot plus link identity | Preserve URL, bytes and SHA-256. A changed PDF at the same URL is a revision. Reordering links alone must not create one |
| Settlement | One per market | Track lifecycle, result, payout, settlement time and corrections independently. Closure alone cannot establish the winning outcome |

Build an explicit allowlist for each projection. Hash canonical UTF-8 JSON with sorted object keys, stable ordering for unordered sets and decimal-safe numeric handling. Preserve whitespace in venue text and the order of outcomes. Exclude polling times, transport fields, prices, volume, generic update timestamps and parser diagnostics. Never hash the entire [Contract](../connectors/models.py) to identify a rule change.

An inline Kalshi clarification may also be the secondary rule itself. Keep both access paths with a common evidence reference and report one source edit. Identical event and series messages remain independently scoped, even if a UI groups them together. Store the raw metadata before the current adapter suppresses duplicate plain text. A new parser or PDF extractor produces a new interpretation of existing evidence and must not be reported as a venue edit.

### Missing evidence and apparent removals

Track coverage per endpoint, scope and field alongside the overall connector status. Evaluate changes only in fields the response authoritatively covers.

- On a timeout, blocked request, parse error, missing parent, bad PDF or incomplete pagination, retain the last good evidence, flag it stale and retry. A partial response may still supply a valid new note.
- For a complete Polymarket collection, mark an absent note as missing on the first clean pass. Confirm absence on a second independent complete pass over the applicable scopes. Append a disappearance observation at confirmation time. Keep all earlier content. An explicit withdrawal state can be recorded immediately.
- Kalshi exposes current metadata with partial historical coverage. Track a previously present field becoming absent on repeated valid detail responses as **no longer observed**. Its removal time and reason remain unknown. A filtered listing, an omitted metadata block or a failed lookup cannot establish withdrawal.
- If an item reappears, append a new transition even when earlier content is reused. Do not silently drop a market because it disappeared from an open listing.

## Incremental collection

### Bootstrap and steady state

1. Select the pilot universe and record a starting boundary before scanning. Start with one weather family per venue and a few known clarification examples. Define the scope in configuration so pilot coverage cannot be mistaken for venue-wide coverage.
2. Discover identifiers and relationships, then queue detail checks. Capture open, closed and historical records separately. Recheck changes since the starting boundary or repeat the scoped sweep where there is no verified update feed.
3. Keep discovery, rule refresh, clarifications, PDF checks and settlement reconciliation independent. A parent change immediately affects linked markets through time-aware joins. It does not require fetching or rewriting every child.
4. Repeat full reconciliation within the declared pilot scope. Compare fresh content against stored heads and log changes missed by incremental polling. Expand only after measuring lag and request cost.

| Stream | Proposed collection strategy |
| --- | --- |
| Kalshi markets | Use [market update filters](https://docs.kalshi.com/api-reference/market/get-markets.md) with `min_updated_ts`, `max_updated_ts` and `mve_filter=exclude` for standard contracts. Avoid status filters in update windows. Follow every cursor, including ties on timestamp |
| Kalshi parents | Poll [events](https://docs.kalshi.com/api-reference/events/get-events.md) and [series](https://docs.kalshi.com/api-reference/market/get-series-list.md) separately using `min_updated_ts`. Request `include_product_metadata=true` for series. Use the scan start as the next safe boundary for lower-bound-only queries. Confirm changed parents with detail reads |
| Kalshi history | Record the [historical cutoff](https://docs.kalshi.com/getting_started/historical_data.md) and reconcile the overlap between current and archive tiers. Preserve market identity across the move. On current-market 404, check the archive before flagging it missing |
| Polymarket catalog | Separate V1/V2 and open/closed [keyset scans](https://docs.polymarket.com/market-data/discover-markets.md). Follow `next_cursor` as `after_cursor` with unchanged filters. A finished scan restarts from the first page next cycle. No complete updated-since change feed was verified |
| Polymarket notices | Independently page [clarifications](https://docs.polymarket.com/market-data/market-details.md#market-clarifications) for tracked market and event IDs. Group shared event requests. Validate scope before attribution. Re-read from offset zero on retry and reconcile by ID. Test repeated-ID batching against individual responses before enabling it |
| Documents | Refresh each distinct approved URL on a separate schedule and after a link change. Use ETag or Last-Modified when available. Reuse a 304 only with a verified prior body. Periodically re-fetch unconditionally and compare bytes |
| Settlement | Follow tracked markets through closure, disputes and finalization. Revisit recently settled contracts for corrections, then reduce frequency. Keep native evidence when normalization is unverified |

**Checks performed during planning.** A live two-page Kalshi query returned four distinct tickers with the exact same update timestamp across the page boundary. Event and series filters also returned records. Gamma accepted two market IDs in either order and returned the same known clarification as the single-market lookup. These checks support pagination and a batching experiment. They do not prove that every amendment advances a parent timestamp.

### Pilot schedule and cost

Start with 25 markets per venue. Poll watchlist definitions and Polymarket clarifications every 5 minutes, parent metadata and discovery every 15 minutes, distinct PDFs daily and after link changes, and reconcile the entire pilot daily. Recheck recently settled items daily for 7 days, then weekly during the pilot. These are adjustable starting values. Report observed delays and the age of the last successful check.

At five-minute intervals, 25 Polymarket markets alone would require 7,200 market-specific clarification requests per day before pagination, event lookups or retries. Group by parent, benchmark batched queries, and cap per-host concurrency and request budgets before expanding. Measure HTTP calls, raw bytes, unique stored bytes and revisions per 1,000 tracked markets. Stop repeated retries on DNS filtering, retain the last good snapshot and surface the outage.

### Transactions and recovery

1. Lease one stream per venue, endpoint, protocol and filter fingerprint. For Kalshi timestamp filters, start at the previous completed boundary minus a 10-minute overlap. Target the scan start minus a 60-second safety margin as the new boundary. Pass it as an upper filter where supported. Lower-bound-only streams may return newer items, which can be processed again safely. Use UTC seconds and tune both margins from measured delays. For Gamma, checkpoint the scan generation and page position instead.
2. Fetch outside the transaction. Write the decoded response bytes to a temporary file, verify the digest and atomically finalize the immutable object. Keep request metadata and errors even if validation fails. A crash may leave an unreferenced object, never a published pointer to unfinished bytes.
3. In a short transaction, check the lease token, record the fetch and validated page, enqueue durable follow-up work and advance the in-progress cursor together. A failed page cannot advance it. Only a completed scan advances that stream's boundary. Discovery progress and successful enrichment are separate metrics.
4. Workers fetch and stage the evidence. Serialize publication with a single locked counter row. Compare each component with its latest accepted state and write observations, revisions, membership changes and work completion atomically. Use a unique logical check ID per scheduled target plus part ID for retry deduplication. Repeated polls with identical bytes still record fresh checks.
5. A repeated or expired cursor restarts the fixed window with deduplication. Quarantine corrupt responses and alert on persistent failure. Reject stale lease holders. Preserve late arrivals for analysis without allowing an older result to overwrite newer live state. Replays use an isolated rebuild or import mode and never move live checkpoints.

## Reader contract and thesis exports

Provide three storage functions before building any server.

- `contract_at(venue, market_id, batch_id)` selects the latest accepted components and memberships at or before that batch, including parent notices, source provenance and the latest coverage checks. Return explicit unknowns before the first observation. Never join to today's parents for a historical query.
- `changes_since(batch_id)` returns ordered changed components, previous and new revision IDs, and affected markets. Resolve relationships on both sides of the change to include detachments. Page only at complete batch boundaries.
- `freeze_dataset(batch_id, scope)` writes a versioned manifest of selected IDs, component revisions, evidence digests, parser versions, scope and exclusions. Export rules and later settlement labels separately. The matching engine can eventually reference the exact two input snapshots used in each decision.

The current [replay reader](../connectors/replay.py) selects the last request per URL. Phase 2 must address archived observations by fetch ID and digest so a later download cannot contaminate an earlier dataset. Existing capture directories remain readable.

### First local acceptance case

The three local Kalshi manifests contained 54 successful fetch records across 39 URLs and 41 distinct verified bodies at planning time. The market endpoint for `KXELONMARS-99` appears three times. Its first and last bodies differ only in bid and ask sizes. The importer should preserve three fetches, two raw bodies and **one initial market definition**, with no subsequent rule edits. Re-import the same immutable manifest using its digest and line ordinal as the import key. Counts must stay fixed. For the next test, modify a copy of the secondary rule and confirm both historical versions remain queryable. Use synthetic fixtures in Git and keep original captures local.

## Proposed implementation sequence

Each row is a reviewable milestone. Split migrations, behavior and tests into focused commits where useful.

| Order | Work | Exit test |
| --- | --- | --- |
| 1 | PostgreSQL setup, migrations, immutable archive and fetch manifest | Import the existing Kalshi captures, verify every digest and repeat the import without duplicate observations |
| 2 | Versioned projections, scope relationships and historical reads | A price-only change creates no rule revision. A → B → A yields three transitions and two distinct payloads. Parent edits affect only the markets linked at the relevant cutoff |
| 3 | Coverage and clarification reconciliation | Failed pages preserve prior evidence. A valid late note first appears when recorded. A repeated Kalshi omission stays distinguishable from a confirmed withdrawal |
| 4 | Durable work queue and venue-specific sync | Crash before and after checkpoint commit, restart with tied timestamps and expire a worker lease. Compare final state with an uninterrupted run |
| 5 | Historical export and change feed | Freeze a dataset, ingest later edits and settlement corrections, then reproduce the original manifest and inputs exactly |
| 6 | Dagster schedules and a 24-hour pilot | Report request cost, storage growth, stale coverage, lag, failed checks and discrepancies found by reconciliation. Restore a database backup and verify referenced objects |

**Next target** — Prove historical rule reconstruction from stored captures plus controlled edits. Once those tests pass, enable scheduled live collection. Keep the matching engine, platform HTTP server, trading operations and order-book ingestion outside Phase 2.
