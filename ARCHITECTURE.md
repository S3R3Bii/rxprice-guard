# What has to be true before a reference is shown?

[The writer](snapshot.py) validates a dated file and records it in [schema version 2](schema.sql). The read path uses [two parameterized queries](queries.sql) inside a consistent transaction. Only the offline writer depends on the schema file. The packaged handler and lookup module in `cloud/` require no writer or schema file at query time.

## One request, two clocks

```json
{"ndc":"00000000001","effective_date":"2026-01-07","knowledge_date":"2026-12-30","unit":"EA"}
```

The request's `effective_date` is the service day. The response's `effective_date` is the date on the source row. The knowledge date limits which files and corrections can be seen. Dates are inclusive and precise to a calendar day. Adding a backdated file can change a historical reconstruction, so intake dates need external evidence.

1. Find the latest snapshot dated on or before service and observed by the cutoff. If none exists return `unavailable`. Earlier coverage alone gives `stale`. A newer partial source never causes a fallback to an older price.
2. Remove sources explicitly replaced by a successor already known at the cutoff. Two remaining versions at the selected date produce `conflict` even if only one mentions the code. The reviewer gets source hashes. This avoids combining mutually inconsistent files.
3. Find the code in that one version. No match gives `unmatched_or_uncovered`. Multiple rows always block a rate. Equal decimal value, unit and effective date give `duplicate`. A difference in any of the three gives `conflict`. A unique row in the wrong unit gives `unit_mismatch`.
4. Only a complete synthetic match yields `ok`. A partial match gives `partial_evidence` with separate candidate fields. The SQLite reader checks the selected file's normalized rows and metadata digest before returning any amount. That extra scan is linear in the number of rows. It is a prototype tradeoff, with no full-scale latency claim. A digest cannot authenticate its own writer.

The [explanation function](core.py) is an internal check on a freshly computed result. It requires an exact NDC, decimal price string, unit and source digest. It rejects extra claims, incomplete evidence, invalid chronology and non-eligible results. Never accept a caller's self-asserted result as trusted. The checks neither ground free text nor identify deliberate forgery of the whole database.

## Local transport and access

The [local HTTP implementation](server.py) accepts a JSON `POST /lookup` with exactly those four fields. It requires one simulated `X-Demo-Role` of `analyst`, a single JSON content type and one length of 1–4,096 bytes. Duplicated keys, ambiguous framing and bad UTF-8 are rejected. The demo log contains timestamp, event and status. If writing the audit fails, the server withholds the result. It does not log request bodies. Clients must avoid private inputs.

The [proxy handler](handler.py) checks an exact configured identity and validates the event before retrieving a snapshot. An event is just data until an authenticated integration supplies it. In the [private AWS trial](AWS-TRIAL.md), both test roles had explicit denies on directly invoking Lambda. The live requests exercised API Gateway. A direct invocation attempt remains untested.

## Optional PostgreSQL path

[The adapter](pg_backend.py) imports one verified SQLite inventory into a fresh schema in a transaction. It remaps source IDs, preserves predecessor links, stores numeric price alongside exact source text and compares the copied rows before commit. Lookups request a read-only repeatable-read transaction. The adapters share a policy, so agreement can miss a common policy bug. PostgreSQL relies on an immutable verified import and database privileges after transfer. It does not rehash the entire source on every read.

[The offline contract suite](test_pg_contract.py) uses SQLite as a SQL double. The separate [nine actual tests](test_postgres.py) ran on a fresh PostgreSQL 18.7 cluster using [an isolated harness](pg_check.py). The harness creates and drops a disposable schema and checks import rollback and reader denials. All 52 annual slices were imported and individually reconciled. Three units were probed on each of three dates. Never target an existing application database.

## Interface validation

[Markup checks](test_dashboard.py) inspect labels, target IDs, live regions, declared contrast and focus rules. [JavaScript checks](dashboard_test.js) exercise the inline client with fake controls and responses, including timeout, delayed completion, mismatched amounts and editing during a comparison. An additional [Chromium exercise](browser_check.py) checked keyboard input, layout, forced colors, live responses and delayed replies. See [the review](REVIEW.md) for limits on interpreting these results.
