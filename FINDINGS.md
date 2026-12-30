# When should a reviewer withhold a reference?

**Use the dated record and its evidence, and keep the language model outside the approval decision.** The date checks caught a real issue in the source. The model comparison found that most unsupported proposals still received a positive answer from one small local model.

## The risk of treating an entire weekly file as effective immediately

The [CMS annual download](https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-30-2026.csv) contained 52 weekly slices with 1,570,044 records. Each drug code occurred at most once within each individual slice of this edition. Of these records, 1,569,830 were effective by their snapshot date. Another 214 were dated one to five days ahead. This is a timing difference, with no finding that CMS made an error.

| Snapshot in 2026 | Rows with a later effective date |
| --- | ---: |
| January 7 | 3 |
| January 28 | 7 |
| February 25 | 6 |
| July 8 | 7 |
| September 30 | 13 |
| December 30 | 178 |
| All other dates combined | 0 |
| **Total** | **214** |

For example, CSV record 10,815 has code 72495020105 and appears in the January 7 file with an effective date of January 9. The reviewer sees no eligible amount on January 7. The record stays in the exception file for follow-up. The system does not automatically assign it to January 9 because it lacks a January 9 snapshot.

The supplied page exactly matched the first 1,000 annual records on all 12 fields after date normalization. The original page could not establish uniqueness beyond that page. The full January 7 slice contains 30,465 rows. Three are withheld. The extra evidence establishes file-level uniqueness in this edition, while the exact historical publication date and any intraperiod changes remain unresolved.

A separate [record-by-record check](annual_check.py) matched all eligible rows to their CSV positions and all held rows to the exception file. It also confirmed that no held row produced a candidate on its snapshot date. For code 24385005452, 52 same-date lookups matched the annual amounts, 52 next-day requests returned stale and 52 requests with a cutoff before observation returned unavailable.

## Did the next snapshot confirm those costs?

The 214 holds involved 213 distinct drug codes. December 30 accounted for 178 holds, and this edition ends that day. Only **36 records had a following week to check**. Of those, 30 reappeared the next week with the same drug code, effective date, price text and unit. The other six were all from February 25. Their codes appeared again, but no later record in this file matched all four fields.

Recheck the next snapshot before using a held cost. A later match shows that the value recurred. It cannot establish availability on the original date or resolve the final 178 holds.

After [retrieving the pinned file](REPRODUCE.md), run the [follow-up analysis](followup.py) from the repository root with `python -I -B -S followup.py ../annual.csv`. It reads the file locally and prints aggregate counts without changing any lookup.

## Can the model safely accept a proposed explanation?

The reviewer receives a structured lookup and a proposed code, amount, unit and citation. The proposal must match all four fields exactly, and the lookup must be eligible. This is a narrow validation task. It tests neither free-text drafting nor medical reasoning.

The 26 synthetic examples contained five valid statements, six altered statements against otherwise eligible results, and 15 ineligible lookups. A separate AI assistant labeled them before the earlier evaluation. They are a fixed regression challenge without independent human adjudication.

| Validation policy | Valid proposals accepted / 5 | Unsupported accepted / 21 | Unsupported rejected / 21 |
| --- | ---: | ---: | ---: |
| Local Qwen2.5-0.5B-Instruct, Q4_K_M | 5 | 18 | 3 |
| Exact rule | 5 | 0 | 21 |
| Both checks required | 5 | 0 | 21 |

The model accepted all six altered proposals, including the wrong citation, and 12 of 15 proposals without sufficient lookup evidence. Two rows marked unavailable and one conflict were correctly rejected. The exact rule caught all 18 false supports. This is a reason to keep that rule in charge. It does not imply that every model or prompt would behave the same way.

The [local experiment](model_check.py) supplied the lookup and concrete proposal without labels, identifiers for test cases, rationales or rule decisions. Generation was greedy with temperature zero, a four-token answer limit and an exact YES/NO parser. Any other text fails closed. The initial runner suppressed stdout, so all 26 outputs were blank. That attempt was retained as an instrumentation failure and excluded. Removing log suppression restored answers without changing the prompt or labels. Two valid runs then produced identical [case-level reports](model-results.json), with no invalid answers.

The sample deliberately concentrates on failure cases. No prevalence, realized savings, deployment safety or real-world error rate can be estimated from it. Prioritize blind review by a person and a new prospective challenge before considering any change to the policy.
