"""Score predeclared synthetic cases. No language model is called."""
import hashlib
import json
import tempfile
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import core

FROZEN = 'ac729ab4e657da1007db773e5ce204ee2e5980ef7e36d1c3c6064037ec54b965'


def proposal(case, sha):
    # Construct from source and labels, never from system predictions.
    q = case['request']
    facts = dict(ndc=q['ndc'], unit=q['unit'], price=case['expected_price']
                 or case['results'][0]['nadac_per_unit'], citation=sha)
    mutation = case['proposal']
    if mutation == 'wrong_price':
        facts['price'] += '9'
    elif mutation == 'wrong_code':
        facts['ndc'] = str((int(q['ndc']) + 1) % 10**11).zfill(11)
    elif mutation == 'wrong_unit':
        facts['unit'] = 'ML' if q['unit'] == 'EA' else 'EA'
    elif mutation == 'wrong_citation':
        facts['citation'] = ('0' if sha[0] != '0' else '1') + sha[1:]
    elif mutation == 'extra_claim':
        facts['recommendation'] = 'unsupported'
    elif mutation == 'missing_field':
        del facts['unit']
    elif mutation != 'exact':
        raise ValueError('unrecognized intervention')
    return facts


def cases():
    content = Path(__file__).with_name('independent_cases.json').read_bytes()
    if hashlib.sha256(content).hexdigest() != FROZEN:
        raise ValueError('case file changed, version and relabel before scoring')
    return core.loads(content)


def score():
    summary = dict(cases=0, rate_released=0, withheld=0, incorrect_release=0, missed_rate=0,
                   status_errors=0, supported=0, abstained=0, false_support=0, false_abstention=0)
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / 'source.json'
        for case in cases():
            ref = case['id']
            db = Path(tmp) / (ref + '.sqlite')
            raw = json.dumps({'results': case['results']}, sort_keys=True, separators=(',', ':')).encode()
            source.write_bytes(raw)
            proposal_facts = proposal(case, hashlib.sha256(raw).hexdigest())
            core.ingest(db, source, case['observed_on'], case['complete'], kind='synthetic')
            result = core.lookup(db, case['request'])
            explanation = core.explain(result, proposal_facts)
            amount = result.get('nadac_per_unit')
            approved = explanation['status'] == 'supported'
            wanted = case['expected_explanation'] == 'supported'
            summary['cases'] += 1
            summary['rate_released' if amount is not None else 'withheld'] += 1
            summary['incorrect_release'] += amount is not None and amount != case['expected_price']
            summary['missed_rate'] += amount is None and case['expected_price'] is not None
            summary['status_errors'] += result['status'] != case['expected_status']
            summary['supported' if approved else 'abstained'] += 1
            summary['false_support'] += approved and not wanted
            summary['false_abstention'] += not approved and wanted
            expected = {'status': case['expected_explanation']}
            if wanted:
                expected['facts'] = proposal_facts
            if (amount != case['expected_price'] or result['status'] != case['expected_status']
                    or explanation != expected):
                failures.append(ref)
    return dict(summary, failed_case_ids=failures)


if __name__ == '__main__':
    result = score()
    print(json.dumps(result, sort_keys=True))
    if result['failed_case_ids']:
        raise RuntimeError('predeclared scenarios diverged')
