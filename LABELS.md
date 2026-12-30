# Synthetic label protocol

These 26 cases test two decisions separately. Can the lookup return a rate? Can the explanation repeat only supported facts? A correct lookup can still produce a rejected explanation.

## How the cases were labeled

A separate AI assistant assigned the expected outcome and rationale for each constructed case from the stated rules, before running the application against this set. The labels do not come from application predictions. The assistant shared the project context, so this is a predeclared challenge set with **no independent human adjudication**. No real prescriptions, patient information or product identities were used. Codes are arbitrary identifiers for the fixtures.

The frozen [case file](independent_cases.json) has SHA-256 `ac729ab4e657da1007db773e5ce204ee2e5980ef7e36d1c3c6064037ec54b965` in UTF-8 with LF endings. The order of rows in the case file is part of the fixture. Each case starts with its own empty store, one source and one observation date. A complete source in this exercise means a synthetic fixture stipulated to have full coverage for its snapshot.

| Case IDs | Expected lookup | Expected explanation |
| --- | --- | --- |
| L01–L05 | 5 eligible | 5 supported |
| L06–L11 | 6 eligible | 6 abstentions on altered proposals |
| L12–L15 | 2 unavailable, 2 stale | 4 abstentions |
| L16–L20 | 2 absent codes, 1 partial match, 2 unit mismatches | 5 abstentions |
| L21–L26 | 2 duplicates, 4 conflicts | 6 abstentions |

## How to score the decisions

Compare the status to `expected_status` and the approved rate to `expected_price`. A null price prohibits an approved rate. A separately labeled candidate on a partial page is permitted for inspection only. Compare the explanation decision to `expected_explanation`. Score false supports separately from rejected valid explanations so that rejecting everything cannot appear to solve the task.

The exact proposal uses the stipulated code, price, unit and source digest. The digest depends on the serialized source bytes and is calculated at evaluation time. Six negative controls each change one aspect of the proposal. On ineligible cases, even an apparently matching proposal must be rejected. A matching amount is insufficient evidence of coverage, uniqueness or provenance.

## What remains open

The case mix intentionally concentrates on boundary conditions. Some fixtures share values to isolate one failure at a time. These counts cannot estimate real-world prevalence, accuracy or clinician safety. The [optional inference check](FINDINGS.md) covers just one local model and one prompt. Repeated runs after inspecting failures are regression tests.

For independent adjudication, use [the blank form generator](blind_review.py) to give a reviewer the dated source rows, request, completeness and concrete proposal without the labels, rationales or system output. Record their decisions before revealing the frozen answers. Resolve disagreements with a second reviewer, retain the original labels and hash any revision as a new version. Keep a fresh set sealed for a future prospective evaluation.
