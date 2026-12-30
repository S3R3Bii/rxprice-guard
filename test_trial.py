"""Offline contract checks for the private trial. No AWS client or trial code is run."""
import ast
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import core
import snapshot

RESOURCES = json.loads((ROOT / 'private-trial.json').read_bytes())['Resources']
PROPS = {name: resource['Properties'] for name, resource in RESOURCES.items()}
CALLER = {'Fn::GetAtt': ['AllowedRole', 'Arn']}
ROUTE = {'Fn::Sub': 'arn:${AWS::Partition}:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/dev/POST/lookup'}


class TrialTests(unittest.TestCase):
    def test_private_api_requires_caller_and_endpoint(self):
        api = PROPS['Api']
        self.assertEqual(api['EndpointConfiguration']['Types'], ['PRIVATE'])
        statements = api['Policy']['Statement']
        for rule in statements:
            self.assertEqual(rule['Action'], 'execute-api:Invoke')
            self.assertEqual(rule['Resource'], 'execute-api:/dev/POST/lookup')
        self.assertCountEqual(
            [(s['Effect'], s['Principal'], s.get('Condition')) for s in statements],
            [('Allow', {'AWS': CALLER}, None),
             ('Deny', '*', {'StringNotEquals': {'aws:SourceVpce': {'Ref': 'GoodEndpoint'}}}),
             ('Deny', '*', {'ArnNotEquals': {'aws:PrincipalArn': CALLER}})])

    def test_proxy_uses_method_scoped_permission(self):
        method = PROPS['Method']
        self.assertEqual(PROPS['Dev']['StageName'], 'dev')
        self.assertEqual(PROPS['Path']['PathPart'], 'lookup')
        self.assertEqual(method['HttpMethod'], 'POST')
        self.assertEqual(method['AuthorizationType'], 'AWS_IAM')
        self.assertEqual(method['Integration']['Type'], 'AWS_PROXY')
        self.assertNotIn('Credentials', method['Integration'])
        self.assertEqual(PROPS['InvokeLookup'], {
            'FunctionName': {'Fn::GetAtt': ['Lookup', 'Arn']},
            'Action': 'lambda:InvokeFunction', 'Principal': 'apigateway.amazonaws.com',
            'SourceAccount': {'Ref': 'AWS::AccountId'}, 'SourceArn': ROUTE})

    def test_comparison_clients_have_same_route_and_no_direct_invocation(self):
        route = PROPS['ClientRoute']
        self.assertCountEqual(route['Roles'], [{'Ref': 'AllowedRole'}, {'Ref': 'DeniedRole'}])
        self.assertEqual(route['PolicyDocument']['Statement'], [
            {'Effect': 'Allow', 'Action': 'execute-api:Invoke', 'Resource': ROUTE}])
        for name in ('Allowed', 'Denied'):
            role = PROPS[name + 'Role']
            self.assertEqual(PROPS[name]['Role'], {'Fn::GetAtt': [name + 'Role', 'Arn']})
            self.assertIn({'Effect': 'Deny', 'Action': 'lambda:InvokeFunction', 'Resource': '*'},
                          role['Policies'][0]['PolicyDocument']['Statement'])
            env = PROPS[name]['Environment']['Variables']
            self.assertEqual(env['KIND'], name.lower())
            self.assertNotEqual(env['GOOD_HOST'], env['OTHER_HOST'])
        for endpoint in ('GoodEndpoint', 'OtherEndpoint'):
            policy = PROPS[endpoint]['PolicyDocument']
            rule, = policy['Statement']
            self.assertEqual(rule['Effect'], 'Allow')
            self.assertCountEqual(rule['Condition']['ArnEquals']['aws:PrincipalArn'],
                                  [CALLER, {'Fn::GetAtt': ['DeniedRole', 'Arn']}])

    def test_no_public_routes_triggers_or_reserved_capacity(self):
        self.assertFalse(PROPS['TestSubnet']['MapPublicIpOnLaunch'])
        for name, resource in RESOURCES.items():
            self.assertNotIn(resource['Type'], {
                'AWS::EC2::InternetGateway', 'AWS::EC2::NatGateway', 'AWS::EC2::Route',
                'AWS::Lambda::Url', 'AWS::Lambda::EventSourceMapping', 'AWS::Events::Rule',
                'AWS::Scheduler::Schedule'})
            self.assertNotIn('ReservedConcurrentExecutions', PROPS[name])
            self.assertNotEqual(resource.get('DeletionPolicy'), 'Retain')

    def test_versioned_artifacts_and_lookup_permissions(self):
        lookup = PROPS['Lookup']
        self.assertEqual(lookup['Code'], {'S3Bucket': {'Ref': 'BucketName'}, 'S3Key': 'lookup.zip',
                                          'S3ObjectVersion': {'Ref': 'CodeVersion'}})
        env = lookup['Environment']['Variables']
        self.assertEqual(env['SNAPSHOT_BUCKET'], {'Ref': 'BucketName'})
        self.assertEqual(env['SNAPSHOT_KEY'], 'trial.sqlite')
        self.assertEqual(env['SNAPSHOT_VERSION'], {'Ref': 'DataVersion'})
        # SQLite binary layout can vary by build. This pin identifies the trial artifact.
        self.assertEqual(env['SNAPSHOT_SHA256'],
                         '2d89bdc13585aa3699f92ef3830943c4bbdef2e5cc526cce92ddba40ba6cc348')
        policy, = PROPS['LookupRole']['Policies']
        self.assertCountEqual(policy['PolicyDocument']['Statement'], [
            {'Effect': 'Allow', 'Action': ['logs:CreateLogStream', 'logs:PutLogEvents'],
             'Resource': {'Fn::GetAtt': ['LookupLogs', 'Arn']}},
            {'Effect': 'Allow', 'Action': 's3:GetObjectVersion',
             'Resource': {'Fn::Sub': 'arn:${AWS::Partition}:s3:::${BucketName}/trial.sqlite'},
             'Condition': {'StringEquals': {'s3:VersionId': env['SNAPSHOT_VERSION']}}}])

    def test_inline_response_digests_match_fresh_synthetic_database(self):
        source = PROPS['Allowed']['Code']['ZipFile']
        self.assertEqual(source, PROPS['Denied']['Code']['ZipFile'])
        # Read only the literal probe cases, without importing the SDK or executing the probe.
        cases, = [ast.literal_eval(node.value) for node in ast.parse(source).body
                  if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'CASES']
        self.assertEqual(set(cases), {'ok', 'stale', 'duplicate', 'conflict'})
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'trial.sqlite'
            snapshot.ingest(db, ROOT / 'demo.json', '2026-01-07', True, kind='synthetic')
            for status, (number, day, digest) in cases.items():
                with self.subTest(status=status):
                    data = core.lookup(db, dict(ndc=f'{number:011}', unit='EA',
                                                effective_date=f'2026-01-{day:02}',
                                                knowledge_date='2026-12-30'))
                    self.assertEqual(data['status'], status)
                    body = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()
                    self.assertEqual(hashlib.sha256(body).hexdigest(), digest)


if __name__ == '__main__':
    unittest.main()
