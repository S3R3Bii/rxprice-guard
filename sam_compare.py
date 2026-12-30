"""Offline controlled SAM comparison for the RxPrice Guard RC3 template."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
from importlib.metadata import version


class OfflineOnly:
    def load(self):
        raise RuntimeError("No managed-policy lookup is expected")


def isolate():
    # This is a standalone process. Do not inherit a real profile or contact AWS.
    for name in tuple(os.environ):
        if name.upper().startswith(("AWS_", "BOTO_")):
            del os.environ[name]
    os.environ.update(AWS_EC2_METADATA_DISABLED="true", AWS_DEFAULT_REGION="us-east-1",
                      AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull,
                      BOTO_CONFIG=os.devnull)

    def local_only(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("Unexpected network request during local transform")

    sys.addaudithook(local_only)


def read_template(raw):
    import yaml

    class TemplateLoader(yaml.SafeLoader):
        pass

    TemplateLoader.add_constructor("!Ref", lambda loader, n: {"Ref": loader.construct_scalar(n)})
    TemplateLoader.add_constructor("!Sub", lambda loader, n: {"Fn::Sub": loader.construct_scalar(n)})
    TemplateLoader.add_constructor("!GetAtt", lambda loader, n: {
        "Fn::GetAtt": loader.construct_scalar(n).split(".", 1)
    })
    doc = yaml.load(raw, Loader=TemplateLoader)
    fn = doc["Resources"]["LookupFunction"]["Properties"]
    if fn["CodeUri"] != "cloud/" or "InvokeRole" in doc["Resources"]["PrivateApi"]["Properties"]["Auth"]:
        raise ValueError("Expected the original RC3 local source and omitted InvokeRole")
    # CloudFormation expects a packaged URI. Both runs receive the same fictitious location.
    fn["CodeUri"] = "s3://example-placeholder-bucket/lookup.zip"
    return doc


def translate(doc, explicit):
    from samtranslator.translator.transform import transform
    source = deepcopy(doc)
    if explicit:
        source["Resources"]["PrivateApi"]["Properties"]["Auth"]["InvokeRole"] = "NONE"
    params = {
        "VpcEndpointId": "vpce-0123456789abcdef0",
        "SnapshotBucket": "example-placeholder-bucket",
        "SnapshotKey": "snapshots/example.sqlite",
        "SnapshotVersion": "example",
        "SnapshotSHA": "0" * 64,
        "AllowedPrincipal": "example-principal"
    }
    return transform(source, params, OfflineOnly())["Resources"]

def inspect(resources):
    # Compare the complete resource maps after removing only the expected generated
    # deployment identity and the field under test. All policy documents remain.
    resources = deepcopy(resources)
    deployment, = [k for k, v in resources.items() if v["Type"] == "AWS::ApiGateway::Deployment"]
    generated = resources.pop(deployment)
    props = generated["Properties"]
    if not props["Description"].startswith("RestApi deployment id: "):
        raise ValueError("Unknown deployment description format")
    del props["Description"]
    resources["Deployment"] = generated
    stage = resources["PrivateApidevStage"]["Properties"]
    if stage.pop("DeploymentId") != {"Ref": deployment}:
        raise ValueError("Stage is not bound to this deployment")
    method = resources["PrivateApi"]["Properties"]["Body"]["paths"]["/lookup"]["post"]
    integration = method["x-amazon-apigateway-integration"]
    permission, = [v["Properties"] for v in resources.values() if v["Type"] == "AWS::Lambda::Permission"]
    return ({
        "credentials": integration.pop("credentials", "(absent)"),
        "security": method["security"],
        "stage": stage["StageName"],
        "deployment_stage": props["StageName"],
        "permission": permission,
    }, resources)


if __name__ == "__main__":
    isolate()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("template", nargs="?", type=Path, default=Path(__file__).with_name("template.yaml"))
    raw = cli.parse_args().template.read_bytes()
    doc = read_template(raw)
    omitted, a = inspect(translate(doc, False))
    none, b = inspect(translate(doc, True))
    if a != b:
        raise ValueError("Unexpected additional resource differences")
    if omitted["credentials"] != "arn:aws:iam::*:user/*" or none["credentials"] != "(absent)":
        raise ValueError("Expected integration difference was not reproduced")
    print(json.dumps({
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "packages": {p: version(p) for p in ("aws-sam-translator", "PyYAML", "boto3", "botocore")},
        "omitted": omitted,
        "explicit_NONE": none,
        "remaining_resources_equal_after_normalization": True,
    }, indent=2, sort_keys=True))
