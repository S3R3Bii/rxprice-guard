# Dated evidence and recovery

## Three inputs with separate provenance

The default [five-row file](demo.json) contains fictional examples. Completeness is stipulated for this small universe. Keep these apart from real inputs. Never label a real file as synthetic.

CMS describes [weekly reference updates](https://www.medicaid.gov/medicaid/nadac). The [methodology](https://www.medicaid.gov/medicaid-chip-program-information/by-topics/prescription-drugs/ful-nadac-downloads/nadacmethodology.pdf) explains how an unchanged reference can retain its earlier effective date. The [data dictionary](https://data.medicaid.gov/api/1/metastore/schemas/data-dictionary/items/de58d5ec-4515-494e-ae3f-620200f72989) describes NDC, unit and effective date. The field called As of Date carries no guarantee of the exact time a specific file was available to a given analyst.

### Annual public file

The [CMS catalog record](https://data.medicaid.gov/api/1/metastore/schemas/dataset/items/fbb83258-11c7-47f5-8b18-5f8e79f7e704) identifies the [2026 CSV](https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-30-2026.csv) and labels it public. The same link appeared in [the catalog export](https://data.medicaid.gov/data.json). The metadata license points to a [government materials notice](https://www.usa.gov/government-copyright) that describes exceptions. The [MIT license](LICENSE) covers the original project code. The public CMS files retain their own terms and are downloaded separately.

The 136,116,436 bytes first retrieved at 2026-12-30 21:30:34 UTC had SHA-256 `0cf1f0c2c24d2bbe18cc69121df8364bb013ce4fcfbce39d69a9fd69cd86e8ed`. The catalog modification time was December 28, 18:07 UTC. The HTTP Last-Modified value was December 28, 20:19:24 UTC. Neither is treated as a per-week publication timestamp. A second retrieval on December 30 at 21:37:11 UTC returned identical bytes. Observation is fixed to this exact edition. The release refuses other bytes until reviewed.

[The annual reader](annual.py) checks the file digest and exact header and streams each contiguous weekly slice. It rejects duplicate codes in one slice, unexpected dates, data drift and incomplete inventories. A future effective date puts the record in a separate local exception file. Other validation failures prevent promotion of the staged build. The data is retrospective. A complete download does not prove point-in-time eligibility for a historical approval.

Each source digest in this path covers the exact weekly CSV records, including line endings but excluding the header. The full-file digest, CSV record number and slice hash are distinct. Row positions retain gaps for holds. The global data row number is the zero-based slice offset plus the one-based original row position. Record count is the number indexed in the slice. Reported count is the annual total. The browser also reports rows held and total rows in the slice. A fresh edition must be reviewed and staged separately. [The reconciliation](annual_check.py) compares the original CSV with the stored values by position.

### Original partial API response

The original page and its tests stay in the local working copy. They are excluded from the smaller archive. The original API resource identifier differs from the annual dataset identifier. The earlier query endpoint did not return the old page in this review. Equivalence was checked directly against the annual CSV.

| Field | Local evidence | Interpreting the field |
| --- | --- | --- |
| Resource ID | `576289ef-c534-5d0c-8262-87f6d266f983` | Embedded in query and schema |
| Source SHA-256 | `69e50f8e50034ddef6802d6d4d396e7da1814c1cf6c2caebeb61a10921edbfb0` | Exact bytes match the supplied manifest |
| Query scope | Offset 0, limit 1,000, reported count 1,570,044 | Count concerns the query. It does not establish a one-day denominator |
| Rows | 1,000 distinct NDCs, 788 EA, 131 ML, 81 GM | Page-level uniqueness only |
| Effective dates | 2025-01-22 through 2026-01-07 | Date carried by each reference |
| As-of date | 2026-01-07 on every row | Snapshot coverage is restricted to this day |
| Observed on | 2026-12-30 | Supplied project record. No original acquisition receipt was attached |
| Published on | Unknown | Kept null. The as-of date is not a publication date |

The local work copy can run `python -I -B -S snapshot.py ../cms.sqlite --sample`. Run it a second time for `already_ingested` and use `--check` instead of `--sample` for read-only validation. The synthetic ZIP excludes this file and its local-only tests. The sample mode requires the original bytes. No download or invented replacement occurs.

## What is stored

- `source` identifies a file by its raw SHA-256 and records source kind, URI, observation date, optional publication date, one snapshot date, counts, offset, resource ID, revision depth and normalized data and metadata hashes. More than one branch can have the same depth. Use the raw hash as the identifier.
- `supersession` links a replacement to each predecessor. Revisions use distinct bytes and explicitly named earlier hashes. Unrelated files with the same snapshot date remain unresolved until a new reviewed file names the competing heads. Same-day replacement is rejected because the clock has no time-of-day evidence.
- `rate` keeps the one-based position in the original results array, eleven ASCII digits with leading zeros, description, effective and as-of dates, positive decimal text and unit. EA means each, ML milliliter, GM gram. No unit conversion is inferred. The source SHA and row number let a reviewer locate the original evidence.

The separate [JSON writer](snapshot.py) accepts UTF-8 JSON up to 32 MiB and one as-of date per file. It checks duplicate keys, calendar validity, chronology, field types, page bounds and price format. It requires effective date ≤ snapshot ≤ observation. A simulated publication date must fall between snapshot and observation. An earlier publication date cannot make a file eligible before its recorded observation. A complete synthetic fixture may omit the total, in which case its own row count defines the universe. A supplied total must reconcile.

Additional CMS files require an explicit `kind='cms'`, the expected raw digest from a separate intake record and matching resource metadata. All such files stay partial. The JSON importer does not combine pages. The annual path instead verifies a single published file. Original weekly vintages, exact publication evidence and correction history are still needed to make historical availability claims.

## Corrections without rewriting history

For two reviewed synthetic files covering the same snapshot date, the writer API supports this sequence. The filenames and dates below illustrate the contract only.

```python
first = core.ingest(db, earlier_file, '2026-01-07', True, kind='synthetic')
second = core.ingest(db, later_file, '2026-01-10', True, kind='synthetic',
                     supersedes=[first['sha256']])
```

Queries through January 9 still see the original. Replaying the same bytes with conflicting metadata is an error. If the actual correction changes **only metadata**, retain the original, obtain a corrected intake record, and rebuild into a different file. Do not backdate the existing source or modify its hash.

## Failure and recovery

1. Keep original extracts and intake records outside the candidate. A validation failure rejects the whole input. A failed write rolls back the source, edges and rates together. Recheck the last good database with `--check`.
2. For corruption, unknown schema or a changed metadata claim, preserve the suspect store and rebuild to a new path using verified files in observation order. No in-place migration is provided. Record each hash, count and parent list, including unresolved versions. Repeating a file must not add rows.
3. Check integrity, foreign keys, source hashes against intake records, normalized row digests, revision links and representative old and new cutoffs. A normalized digest alone cannot reconstruct the input bytes. Reconcile any unexplained difference before switching the local reader. Keep a verified prior file for rollback.
4. The cloud design would require a new digest and object version for any rebuilt snapshot. A source JSON hash, the SQLite object hash and a code package digest refer to different artifacts.
