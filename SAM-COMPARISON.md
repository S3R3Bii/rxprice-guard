# What changing InvokeRole actually changed

The local translator removed the caller credentials mapping when `InvokeRole` was set to `NONE`. The client still needed IAM authorization in the generated API definition. That difference is consistent with the API Gateway error in the [second deployment](CLOUD-REVIEW.md). The first failure concerned Lambda capacity, which this setting does not change.

The [live trial](AWS-TRIAL.md) used native CloudFormation and a narrower invocation permission. It did not deploy either translation.

## Controlled comparison

I translated the [RC3 template](template.yaml) twice. Both runs replaced the local code directory with the same fictional S3 URI because the translator expects a packaged location. The only difference between the two inputs was `PrivateApi.Properties.Auth.InvokeRole`. The script disables inherited AWS settings, uses placeholder parameters and blocks Python network lookups and connections. It makes no request to AWS.

| Generated setting | Omitted | Explicit `NONE` |
| --- | --- | --- |
| Integration credentials for `POST /lookup` | `arn:aws:iam::*:user/*` | Property absent |
| Method security | `AWS_IAM` | `AWS_IAM` |
| Explicit API stage | `dev` | `dev` |
| Deployment's StageName property | `Stage` | `Stage` |
| Lambda invoke permission | API Gateway service, same API, `*/POST/lookup` | Same |

The generated deployment identifier changed with the API definition. The script checks that each explicit stage refers to its own deployment, then normalizes the generated identifier, its description and that reference. Once the tested credentials field is set aside, **the remaining resource maps match**, including the Lambda execution role and API resource policy.

## Interpretation

Client authorization and the identity API Gateway uses to invoke the function are different checks. The generated Lambda permission still covers all stages of that API for this method and path. A private trial should verify the effective stage boundary, endpoint policy, intended caller and function permission together. The CloudFormation events identify the service errors. Neither transform establishes live reachability, successful invocation or a deployed fix.

## Reproduce

Use a separate environment outside the source directory. The recorded run used Python 3.10.11 with the following versions. Package installation needs network access. The comparison itself runs offline.

```sh
python -m pip install aws-sam-translator==1.118.0 PyYAML==6.0.5 boto3==1.45.11 botocore==1.45.11
python -I -B sam_compare.py template.yaml
```

The [comparison script](sam_compare.py) prints the two generated permission documents, method security, stages, credentials and input digest. The tested template SHA-256 was `f7f7fbc767e6c8b3cefb005a823b255790381db311ddb23078e61317e211ef63`. The translator can print a warning about unpublished metrics at process exit. The test does not publish metrics.
