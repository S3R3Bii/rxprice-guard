# Can a private lookup reproduce the reviewer's answer?

The private API returned all five expected results on a repeat run. The **first two requests timed out** on the client, even though the backend completed them. A reviewer who sees a timeout should leave the cost unresolved. A request that fails to return evidence says nothing about whether the source contains a price.

On December 30, 2026, a temporary stack in US East (N. Virginia) reached `CREATE_COMPLETE`. The exercise used five fictional rows from [demo.json](demo.json). The annual CMS file, the local dashboard and the language model stayed outside AWS. The results below summarize console observations. Account identifiers, raw logs and credentials are excluded.

## What the caller saw

The first console invocation was refused while Lambda was still provisioning the client. After activation the client used a seven-second socket timeout. Both initial requests for the same code reported `TimeoutError`. CloudWatch showed two initializations and two successful lookup executions lasting 7,656.49 and 6,836.68 ms. These durations exclude part of the client round trip. A late success on the server cannot repair a missed response at the client.

After stack creation finished, the unchanged caller repeated the sequence. The test compared HTTP status and the SHA-256 of the complete response after sorting JSON keys and removing formatting whitespace. The [offline checks](test_trial.py) reconstruct the expected results from a fresh database. This checks agreement with the local implementation. Both paths share the same lookup logic.

| Request | Observed on repeat | Full response matched |
| --- | --- | --- |
| January 7, code ending 1 | 200 · candidate of 2.10 per EA | Yes |
| Same request again | 200 · same candidate | Yes |
| January 8, code ending 1 | 200 · stale evidence | Yes |
| January 7, code ending 2 | 200 · duplicate | Yes |
| January 7, code ending 3 | 200 · conflict | Yes |

All requests used 2026 dates, unit EA and a December 30 knowledge cutoff. Only the first two results supplied a candidate. The probe labels the first two positions `cold` and `warm`. Those labels describe order. The client did not measure cache state. The repeat client took 1,175.04 ms for seven attempted requests in total. This small exercise cannot establish availability or typical latency.

## What happened without authorization?

| Test | HTTP result | Probe's stricter denial check |
| --- | --- | --- |
| Unsigned request at the expected endpoint | 403 | Failed |
| Signed request through the second endpoint | 403 | Failed |
| Different signed role at the expected endpoint | 403 | Failed |

**Both clients reported an overall failure.** Each denial had to include a nonempty lowercase `message` field in a JSON object without an application `status`. The probe recorded `unknown` for all three bodies. It discarded the bodies, so the exact formatting and denying service remain unknown. The 403 status alone cannot identify which policy acted.

Across the two lookup sequences, the backend log view showed ten starts, ten ends and ten reports. The application logged the same five statuses twice, with no additional lookup for the denied requests visible in that window. The observed status lines contained event type, result and HTTP code. No drug code or date was visible in those lines. Log retention was set to one day. This is corroboration at the group level. There was no per-request trace across services.

For another test, record an allowlisted error category and response shape without capturing bodies, establish a correlation ID and measure separate connection, initialization and read times. Keep the failed checks in the record. Direct invocation denial, deliberately bad S3 versions and hashes, larger files, sustained load and production controls were outside the live test.

## What changed after the rollbacks?

[CloudFormation history](CLOUD-REVIEW.md) showed two different failure causes. This [native CloudFormation template](private-trial.json) makes no concurrency reservation. API Gateway checks the caller with IAM. Its integration omits caller credentials and uses Lambda permission scoped to the account and the exact API, stage, method and path. This is a separate implementation from the [SAM experiment](SAM-COMPARISON.md). The original YAML candidate remains untested on AWS.

Two clients shared a private subnet with two interface endpoints. Each role could attempt the same method and had an explicit deny on direct function invocation. The API policy required the designated endpoint and caller. The Python 3.14 lookup function checked an exact session identity and read a specific version of one S3 object. It verified the file hash before using SQLite. The second endpoint and role served only as comparison cases.

## Rebuild without AWS

From a clean checkout, use a new sibling directory for each run.

```sh
python -I -B -S verify.py
python -I -B -S build_trial.py ../trial-files
```

[The builder](build_trial.py) uses local files only. CPython 3.14.11 on Windows reproduced the trial artifacts byte for byte. Other SQLite or compression builds can change the bytes. The builder pins the actual snapshot digest in the generated template.

| Artifact | SHA-256 |
| --- | --- |
| lookup.zip | `ddfe6d8a71010497f063181e563efcb62bb5efe4a8c9c3c80a91f622d150bbea` |
| trial.sqlite | `2d89bdc13585aa3699f92ef3830943c4bbdef2e5cc526cce92ddba40ba6cc348` |
| private.json | `f62a37ce151ec28eaee202741e09c31b245fbc03470f748d0affd518daa379f1` |

Repeating the live test creates billable resources. Review the [preflight and teardown checklist](RELEASE-PLAN.md) first. Use a new private, versioned bucket in the same region. Supply its name and the exact object version IDs as `BucketName`, `CodeVersion` and `DataVersion`. Use the matching generated template with IAM resource creation acknowledged. Wait for stack readiness. Invoke each of the two client functions once, synchronously, with an empty event. They ignore event contents. Never pass credentials into an event. Check the returned fields individually and compare with the lookup log group before cleanup.

## Cleanup

CloudFormation reported `DELETE_COMPLETE` for all 23 resources and the stack. That includes the two endpoints, three Lambda functions, temporary roles, API, VPC and log groups. Separate regional views showed no remaining endpoints or network interfaces. S3 confirmed three object deletions with zero failures and successful removal of the versioned bucket. No service is available at a public URL. The local demo continues to work without an AWS account.

CloudFormation waited for the shared Lambda network interface to disappear. Leave the execution role in place during cleanup so Lambda can release that interface. The preflight cost calculation was an estimate. Resource deletion alone cannot establish the final charge.
