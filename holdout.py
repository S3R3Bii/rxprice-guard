"""Separate synthetic holdout. Labels authored from scenario facts, not independently audited."""
import json, sqlite3, tempfile
from pathlib import Path
from contextlib import closing
import core

def row(ndc, date, price, unit='EA'):
    return {'ndc':ndc,'ndc_description':'Holdout','effective_date':date,'as_of_date':date,'nadac_per_unit':price,'pricing_unit':unit}
old = [row('00123456789','2025-04-01','1.25')]
new = [row('00123456789','2025-04-08','1.80'), row('00011112222','2025-04-08','3.50'),
       row('00011112222','2025-04-08','3.50'), row('00033334444','2025-04-08','4.10'),
       row('00033334444','2025-04-08','4.20'), row('00055556666','2025-04-08','2.70','ML')]
cases = [
    ('old','00123456789','2025-04-01','2025-04-02','EA','1.25'),
    ('new','00123456789','2025-04-08','2025-04-09','EA','1.80'),
    ('not_yet_known','00123456789','2025-04-08','2025-04-02','EA',None),
    ('duplicate','00011112222','2025-04-08','2025-04-09','EA',None),
    ('conflict','00033334444','2025-04-08','2025-04-09','EA',None),
    ('wrong_unit','00055556666','2025-04-08','2025-04-09','EA',None),
    ('right_unit','00055556666','2025-04-08','2025-04-09','ML','2.70'),
    ('unknown','99988877766','2025-04-08','2025-04-09','EA',None),
    ('stale','00123456789','2025-04-16','2025-04-09','EA',None),
]
with tempfile.TemporaryDirectory() as td:
    p = Path(td)
    db = p / 'holdout.sqlite'
    for i, (rows, observed) in enumerate([(old,'2025-04-02'),(new,'2025-04-09')]):
        f = p / ('source' + str(i) + '.json')
        f.write_text(json.dumps({'results':rows}), encoding='utf-8')
        core.ingest(db,f,observed,True,kind='synthetic')
    totals = {'naive':[0,0,0], 'guard':[0,0,0]}
    for name, ndc, service, known, unit, expected in cases:
        with closing(sqlite3.connect(db)) as c:
            r = c.execute('SELECT price FROM rate WHERE ndc=? ORDER BY as_of DESC,id ASC LIMIT 1',(ndc,)).fetchone()
        naive = r[0] if r else None
        result = core.lookup(db,{'ndc':ndc,'effective_date':service,'knowledge_date':known,'unit':unit})
        guard = result.get('nadac_per_unit') if result['status'] == 'ok' else None
        print(name, 'expected=', expected, 'naive=', naive, 'guard=', guard, 'status=', result['status'])
        for kind, value in (('naive',naive),('guard',guard)):
            totals[kind][0] += value is not None
            totals[kind][1] += value is not None and value != expected
            totals[kind][2] += value is None
    for kind, (priced, wrong, abstain) in totals.items():
        print(kind, 'priced=', priced, 'wrong_priced=', wrong, 'abstain=', abstain, 'coverage=', priced/len(cases), 'wrong_per_case=', wrong/len(cases))
