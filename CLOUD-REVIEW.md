# Why the rollback is still unexplained

Both earlier AWS stacks reportedly rolled back before end-to-end testing. The [offline comparison](SAM-COMPARISON.md) reproduced the effect of changing one SAM parameter in the RC3 template. The original stack events, exact inputs and function package remain unavailable, so the cause of either rollback is unknown.

## What the files establish

[The comparison](cloud_review.py) checks both expected digests and compares the submitted console draft to the ZIP's [template](template.yaml). Given the separately held attachment, run `python -I -B -S cloud_review.py PATH_TO_CONSOLE_DRAFT`. This is an exact text comparison, with byte-order marks and line endings normalized for the diff. No YAML validation or SAM transformation takes place.

| Element | ZIP | Attached console draft | Why the difference matters |
| --- | --- | --- | --- |
| API auth | `DefaultAuthorizer: AWS_IAM` | Also `InvokeRole: NONE` under `PrivateApi.Properties.Auth` | Candidate change to the integration identity. The requested client authorization remains IAM |
| Function package | Local `cloud/` directory | Bucket reference with `artifacts/lookup.zip` | Packaged code is missing. This key has no pinned code version in the draft |
| Reserved concurrency | 1 | Property omitted | A separate change that could affect provisioning and cost controls |
| File details | Earlier description | New description and UTF-8 byte-order mark | No evidence that either caused a failure |

The comparison draft is excluded from the repository. Its SHA-256 is `56769b813d4ab5a66b12b4e0c702df9b43719049240ab7ddd8b5b6da689a36ef`. It remains a separate unmodified input. This comparison does not establish that the ZIP template was the actual failed console input.

## Which permission is under discussion?

The client signs a request to the private API. Gateway then needs authority to invoke the function. The function's execution role instead controls what its code can read and log. Altering a setting in one path cannot establish success in the others.

The hypothesis predicts an unwanted caller-credentials setting in the **transformed integration**, followed by a failure attributable to that setting. Before any future cloud attempt, recover the exact failing input and translator version. Transform the same input twice offline in a separately approved environment, changing only `Auth.InvokeRole`. Diff the integration credentials, security requirements, stage and generated Lambda permission, including source ARN, method and route. Compare the earliest causal resource failure and message from each stack with those diffs. Redact identifiers before retaining evidence.

If both definitions are equivalent, the failed operation predates integration creation, or the events instead identify package retrieval, quota, runtime, role or policy errors, investigate that evidence first. The available files cannot rule out those alternatives. A successful local transform alone would still leave runtime access untested.

## Other findings from the draft

- Both API policies contain a broad allow with a deny for a different source endpoint. The endpoint condition is not an individual caller allowlist. Inspect the effective endpoint, resource and identity policies and restrict the intended method and principal before any trial. Client IAM and endpoint enforcement are unverified.
- The previous handler accepted an identity prefix ending in a slash. The revised [handler](handler.py) requires an exact configured ARN of a restricted supported shape. An assumed-role session string can change. Validate the actual signed event and intended identity model. A fabricated event can still carry any identity if direct invocation is permitted.
- The function policy names one object key for version reads, while the application checks the configured version and SHA-256. Distinguish this from a policy restricting access to that one version. Inspect version permission, object encryption, logging scope, retention and the code artifact separately. The [storage draft](storage.yaml) does not prove any bucket exists or has been removed.
- The proposed runtime is Python 3.14. A portable CPython 3.14.11 ran the offline suite. The controlled transform does not build the Lambda artifact or exercise the runtime in AWS. The 15-second timeout, 128 MiB memory, 50 MiB download ceiling, cold retrieval and row-integrity scan require measurement. No service quota, cost, resource inventory or deletion state was checked.

See [the gated test and cleanup plan](RELEASE-PLAN.md). No infrastructure or role change is included in this revision.
