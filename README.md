# RxPrice Guard

A pharmacy reviewer needs to know whether a reference cost applied on a specific day and whether the evidence was available when the decision was made. Across the [2026 CMS file](https://data.medicaid.gov/dataset/fbb83258-11c7-47f5-8b18-5f8e79f7e704), **214 records had an effective date after their weekly snapshot**. RxPrice Guard sets them aside, preserves their source positions and lets the reviewer trace the result to the file.

Keep the decision in explicit rules. On a small synthetic test, a local language model accepted **18 of 21 unsupported proposals**. Requiring agreement with the rules caught those mistakes but added no correct decisions. The model is available for research only. It has no role in returning an amount.

[View the case study](https://james-jean-data-science.s3r3bii.chatgpt.site/rxprice-guard/) · [Read the results](FINDINGS.md) · [Check the CI runs](https://github.com/S3R3Bii/rxprice-guard/actions/workflows/ci.yml)

## Would a later file confirm an early cost?

Only 36 of the 214 held rows had a subsequent week in this file. Of those, 30 matched the next week on drug code, effective date, price and unit. Six never matched exactly in a later snapshot. The other 178 came from the last week of the year. Their outcome is unknown. That is why the prototype requires new evidence before a reviewer can use an early cost.

## Why the dates change the answer

| Service date | Knowledge date | What the reviewer can see for code 24385005452, unit EA |
| --- | --- | --- |
| January 7, 2026 | December 30, 2026 | A candidate of 0.26341 per EA in CSV record 1, effective December 17, 2025 |
| January 8, 2026 | December 30, 2026 | Earlier snapshot only. Coverage for the next day remains uncertain |
| January 7, 2026 | December 29, 2026 | File unavailable at this cutoff under the project's observation rule |

The annual file was observed on December 30. Its rows can help with a retrospective review. They cannot by themselves establish the exact publication history an analyst saw in January. The interface therefore shows a candidate only. NADAC is an acquisition-cost reference. Do not use this prototype for care, payment decisions or patient pricing.

## Run a fictional example

From a clean source directory with Python and Node available, run the following commands. The last starts a temporary service on a random loopback port and opens the local page. Stop it with Ctrl+C.

```sh
python -I -B -S verify.py
node dashboard_test.js
python -I -B -S desk.py --open
```

Select **Compare dates**. For January 7 the fictional code 00000000001 returns 2.10 per EA. January 8 shows stale evidence. Change the code to 00000000002 for a duplicate or 00000000003 for a conflict. Open the source details to inspect the evidence. The analyst header is a simulation anyone can set.

## What if the next file fails?

Run `python -I -B -S demo_refresh.py` to try the [local refresh and rollback exercise](BATCH-REFRESH.md). A damaged update left the prior candidate available. Rolling back to an earlier snapshot withheld the later value. Scheduled refresh starts off. This local extension is separate from the AWS lookup test.

## What was verified

Both SQLite and a disposable PostgreSQL instance imported 1,569,830 eligible rows. The independent CSV check accounted for every indexed row and each withheld record. The browser exercise covered dates, keyboard use, source details, permission failures and delayed responses. The [findings](FINDINGS.md) separate the measured results from their limitations.

In a [temporary private AWS trial](AWS-TRIAL.md), the first two requests timed out. On repeat, all five responses matched the local results. Three access checks returned HTTP 403. The probe could not verify the denial messages. Keep a timed-out request unresolved until the reviewer has the evidence.

![Local reference lookup and private AWS trial with synthetic records](architecture.svg)

[Reproduce the full data and model checks](REPRODUCE.md) · [Data and recovery](DATA.md) · [Architecture](ARCHITECTURE.md) · [Tests and scope](REVIEW.md) · [Labeling protocol](LABELS.md)

## What runs where

The application runs locally. The GitHub Actions workflow specifies offline tests on Windows with three Python versions and a separate dashboard check. PostgreSQL, the annual data, browser checks and model evaluation are separate experiments. The tests use synthetic lookups and contain no patient records.

[CloudFormation events](CLOUD-REVIEW.md) explain two earlier rollbacks. Lambda rejected a concurrency reservation on the first attempt. On retry, API Gateway rejected caller credentials with a resource policy. Neither attempt reached an end-to-end test. The [offline comparison](SAM-COMPARISON.md) isolates the second issue. The [trial template](private-trial.json) uses a separate implementation. The [checklist](RELEASE-PLAN.md) covers live tests and cleanup.

Original code is available under the [MIT license](LICENSE). The CMS source files, model weights and third-party tools are separate downloads subject to their own terms.
