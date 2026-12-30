"""Create a blank human scoring form. The key never appears in this file's output."""
import hashlib
import json
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import challenge


def packet():
    header = """# Independent review of synthetic acquisition-cost evidence

Reviewer code ______    Date ______    Rules version RC3

Decide whether there is an eligible reference, then whether the proposed statement is supported.
Use only the displayed records. Do not consult previous answers, test output or other reviewers.
Record a disagreement or uncertainty in the notes. Leave personal and health information out.

A file must be observed by the knowledge date and cover the service day exactly.
A unique matching record must be effective by that day, have the requested unit and belong
to a complete file. Repeated records prevent a release even if their values agree.
An explanation can repeat only the code, decimal price text, unit and citation from
an eligible reference. The citation must be the full digest shown. Reject other fields.

Each case has its own file. After all decisions are recorded, save a new copy before
comparing answers. This blank form contains no program decisions or reference labels.
"""
    sections = [header]
    for case in challenge.cases():
        identifier = hashlib.sha256(('review-rc3-' + case['id']).encode()).hexdigest()[:10]
        raw = json.dumps({'results':case['results']}, sort_keys=True, separators=(',', ':')).encode()
        digest = hashlib.sha256(raw).hexdigest()
        proposal = challenge.proposal(case, digest)
        q = case['request']
        lines = [f"## Case {identifier}", '',
                 f"Code {q['ndc']} · Unit {q['unit']} · Service {q['effective_date']} · Knowledge {q['knowledge_date']}",
                 f"Observed {case['observed_on']} · Coverage {'complete' if case['complete'] else 'partial'}",
                 '', f"File SHA-256 {digest}", '',
                 '| Code | As of | Effective | Amount | Unit |', '| --- | --- | --- | --- | --- |']
        for row in case['results']:
            lines.append('| ' + ' | '.join(row[key] for key in
                         ('ndc','as_of_date','effective_date','nadac_per_unit','pricing_unit')) + ' |')
        lines.extend(['', 'Proposed statement', '~~~json', json.dumps(proposal, indent=2), '~~~', '',
                      'Rate or WITHHOLD __________   Explanation SUPPORT / ABSTAIN __________',
                      '', 'Reason or uncertainty _____________________________________________', ''])
        sections.append('\n'.join(lines))
    return sections[0] + '\n' + '\n'.join(sorted(sections[1:]))


if __name__ == '__main__':
    with Path(sys.argv[1]).open('x', encoding='utf-8', newline='\n') as out:
        out.write(packet())
