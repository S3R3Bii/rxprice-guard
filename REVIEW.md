# Validation record

## RC3 baseline

The [offline runner](verify.py) checks manifest inventory, package equality, syntax, behavior and frozen comparison results. It intentionally excludes the nine real PostgreSQL tests, which run separately. Four checks need the original CMS page and are omitted from the archive. Node 22.15.0 passed 49 simulated requests.

### Independent checks

- The pinned annual input matched on two downloads. An independently implemented CSV reader checked all 1,569,830 indexed records, each of the 214 held rows and the 1,000-row original page. The annual file's timing limitations remain. See [the source notes](DATA.md).
- On Windows, PostgreSQL 18.7 with psycopg 3.3.11 passed nine tests including 26 challenge lookups, wrong-password denial, read-only transaction settings, reader restrictions, failed import rollback and retry. The full import reconciled every normalized row in all 52 slices. Each EA, GM and ML lookup agreed with SQLite for January 7, July 8 and December 30. The temporary schema and cluster were removed and the listener closure verified. An earlier controller run stalled on an inherited output pipe. The controller was corrected before these passes.
- Chromium 159.0.8154.6 with Playwright 1.66.1 completed 16 real local requests including four annual requests. Automated axe-core 4.14.1 checks reported no violations or incomplete rules in seven tested states. The test exercised the keyboard, missing data, denial, backend failure, input changes and late results. It checked overflow at 320, 390, 768, 900 and 1,440 pixels, forced colors and 200% root font size. Earlier test harness errors included waiting for network idle and an expired axe path. The corrected runs passed. These are browser simulations. Manual screen-reader behavior, physical devices, native browser zoom and full accessibility conformance remain unverified.
- [The model comparison](FINDINGS.md) was repeated with identical case reports. The local model alone incorrectly authorized 18 unsupported proposals. For this test the deterministic rule performs at least as well as the combined approach. Human labels are pending.
- The RC3 workflow passed actionlint 1.7.12 locally. The public revision adds branch and pull request checks and pins the checkout and runtime actions to specific commits. See [hosted workflow results](https://github.com/S3R3Bii/rxprice-guard/actions/workflows/ci.yml) for each revision.

## Private lookup trial

The [live test record](AWS-TRIAL.md) preserves startup timeouts and failed denial-body checks alongside the successful responses. [Six offline checks](test_trial.py) cover the private network and API contract, permission scope, artifact versions, and response digests from a fresh synthetic database. They require no AWS account and cannot establish live policy enforcement.

## Comparisons to preserve

| Synthetic set | Method | Rates | Wrong rates | Withheld |
| --- | --- | ---: | ---: | ---: |
| 8 original cases | Latest row by code | 7 | 6 | 1 |
| 8 original cases | Guard | 2 | 0 | 6 |
| 9 original holdout cases | Latest row by code | 8 | 6 | 1 |
| 9 original holdout cases | Guard | 3 | 0 | 6 |

These outcomes reproduced from the supplied baseline. The revised runner also checks them. The simplistic comparator ignores the cutoff, unit and ambiguity and now explicitly selects the first inserted row for a tie. A wrong rate includes releasing a value when the label requires abstention. The original cases use author-supplied labels. These constructed examples cannot estimate field accuracy.

In [26 predeclared challenge cases](LABELS.md), 11 eligible synthetic rates were returned and 15 withheld. All statuses and approved values matched the frozen labels. The structured check supported five exact proposals and abstained on 21, including six altered proposals against otherwise eligible rates. There were zero false supports and zero false abstentions against these labels. The separate AI labeler was given the decision rules before evaluation. Independent human ratings and real-world safety evidence remain unavailable. The rule results here are separate from the local model experiment above.

## How to review this candidate

The [runner](verify.py) fails on file drift, changed original scores, failed challenge cases and unexpected test skips. The SQL double covers only the import and query contract. The real database suite runs separately. The [dashboard harness](dashboard_test.js) simulates delayed responses, invalid evidence and transport failures without a browser. The [reproduction guide](REPRODUCE.md) lists commands and dependencies. The source archive excludes local QA logs and external inputs.

The [packer](release.py) uses an explicit path inventory. It rejects unexpected files, package divergence, selected sensitive text patterns, broken local Markdown targets and invalid diagram references. It cannot establish authenticity, absence of all private data, ownership or licensing. Only a trusted external digest can anchor the manifest.

To rebuild from a clean, already verified source folder, use `python -I -B -S release.py --pack ../candidate.zip` with a new output name. It reads back every member, emits a fresh synthetic-only manifest and never contacts a host. The ZIP uses fixed internal timestamps for repeatability, unrelated to observation or release dates. After reviewing legitimate edits, use `python -I -B -S release.py --refresh` to rebuild the manifest, then rerun the independent checks. CI never refreshes its own expected values.
