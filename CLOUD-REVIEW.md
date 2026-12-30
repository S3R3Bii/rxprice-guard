# Why two private AWS deployments rolled back

The two attempts failed at different stages. The first stopped while AWS was creating the lookup function. The second reached API deployment. Neither produced an end-to-end lookup result.

A [subsequent live trial](AWS-TRIAL.md) used a different CloudFormation template. Keep its results separate from these historical failures.

## What the console showed

The CloudFormation event histories for December 30, 2026 in US East (N. Virginia) identified the initiating failures. The table summarizes the service messages without resource or request identifiers.

| Attempt | First resource failure | Implication |
| --- | --- | --- |
| First | Lambda rejected a reservation of one concurrent execution. It would have left fewer than the required five unreserved executions. | Check the available pool before requesting a reservation. A change to the API integration cannot address this failure. |
| Retry | API Gateway rejected caller credentials on an integration with a resource policy. | Check how the gateway invokes Lambda. CloudFormation then cancelled creation of a Lambda permission. That cancellation was a consequence of the failed deployment. |

Both stack histories later showed `DELETE_COMPLETE`. That status describes the stacks. It does not establish whether there were residual charges or resources outside them.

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

The [controlled SAM comparison](SAM-COMPARISON.md) used the unchanged RC3 template as its baseline. With `InvokeRole` omitted, the generated integration used the caller’s credentials. Setting it to `NONE` removed that mapping while preserving IAM authorization for callers. This matches the failure mechanism in the second event history. The offline test cannot reconstruct the exact historical deployment or prove that the route works.

## Other findings from the draft

- Both API policies contain a broad allow with a deny for a different source endpoint. The endpoint condition is not an individual caller allowlist. Inspect the effective endpoint, resource and identity policies and restrict the intended method and principal before any trial. These drafts alone cannot establish which requests AWS would deny.
- The previous handler accepted an identity prefix ending in a slash. The revised [handler](handler.py) requires an exact configured ARN of a restricted supported shape. An assumed-role session string can change. Validate the actual signed event and intended identity model. A fabricated event can still carry any identity if direct invocation is permitted.
- The function policy names one object key for version reads, while the application checks the configured version and SHA-256. Distinguish this from a policy restricting access to that one version. Inspect version permission, object encryption, logging scope, retention and the code artifact separately. The [storage draft](storage.yaml) does not prove any bucket exists or has been removed.
- The proposed runtime is Python 3.14. A portable CPython 3.14.11 ran the offline suite. The controlled transform does not build the Lambda artifact or exercise the runtime in AWS. The 15-second timeout, 128 MiB memory, 50 MiB download ceiling, cold retrieval and row-integrity scan require measurement. The offline experiment does not measure cloud usage, billing or performance.

See the [private test and cleanup plan](RELEASE-PLAN.md) for the evidence needed to evaluate a deployment.
