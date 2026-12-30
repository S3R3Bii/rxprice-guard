# Private trial and recovery plan

This repository starts from the RC3 source archive. The local dashboard requires no cloud configuration. The [completed lookup exercise](AWS-TRIAL.md) records which checks actually ran. No workflow deploys AWS infrastructure. Use the broader checklist below to plan any repeat.

## Evidence still needed

[The local checks](REVIEW.md) now cover the year-end file, a disposable PostgreSQL cluster, desktop and mobile-width Chromium, automated accessibility rules and a single local model. Preserve the original weekly vintages, release timestamps, corrections and rights evidence if those become available. The annual reconstruction cannot replace them.

Collect independent judgments using the [blind protocol](LABELS.md). Preserve disagreements and evaluate a fresh sample. Test with a human screen-reader user and real mobile hardware. The local model missed unsupported statements, so keep it out of the decision path.

## Private AWS trial

Check both [historical failure conditions](CLOUD-REVIEW.md). Verify that any Lambda reservation leaves enough shared concurrency and inspect the integration credentials alongside the API resource policy. Agree on an isolated account boundary, region, permitted principals, permitted inventory actions, existing shared resources, ownership tags, stop time, teardown owner and hard spending decision. Verify prices and quotas at that time. Record estimates separately from charges measured after teardown.

Estimate endpoint hours per availability zone plus data, client compute and storage, any network or NAT charges, API requests, function requests and duration, object versions and operations, and log ingestion and retention. Include idle time through verified deletion. A budget alarm alone does not cap charges. Stop if costs cannot be bounded. Start with synthetic data. Do not deploy merely to discover a cause.

| Check | Evidence required before passing |
| --- | --- |
| Preflight | Redacted preexisting inventory, approved estimate and deadline, one-variable transform comparison, reviewed effective policies, code digest and exact snapshot version and digest |
| Private reachability | Authorized endpoint, signed allowed request and exact expected response. Unsigned, wrong caller and wrong endpoint denied. Confirm the denial layer rather than inferring it from a generic failure |
| Invocation boundary | Gateway can invoke only the intended route. Untrusted direct Lambda invocation is denied, including events with fabricated identity |
| Source checks | Exact version allowed. Wrong key, version, hash and oversized payload fail closed. Compare cold and warm read results. No unrelated reads or writes |
| Output and logs | Compare the same dated requests with local evidence. Confirm true status, response, timing, trace correlation, redaction, retention and no request payload in execution logs |
| Stop conditions | Stop on unintended exposure, unexpected cost, uncontrolled access, unverifiable resource ownership, deadline or failed checks. Preserve sanitized failure evidence and start cleanup |

## Teardown and independent readback

Plan cleanup even if stack creation fails. Compare with the preflight inventory and act only on approved test-owned resources. Account for API stages and permissions, functions and versions, temporary policies and roles, log groups, the test client, network interfaces, endpoints, security groups and any temporary compute or storage. Versioned buckets require accounting for every test object version, delete marker, multipart upload and artifact before bucket removal. Preserve shared resources and approved redacted evidence. Inspect failed deletions and retained resources. Independently query the inventory after cleanup and again after cost data catches up. Record residual resources or charges explicitly. A rollback message does not prove a zero balance.
