import sqlite3
from contextlib import closing
from test_core import CoreTests
import core

# Hand-labeled by the project author from synthetic fixture facts, not independently audited.
cases = [
 ('old', '00000000001', '2026-01-01', '2026-01-01', 'EA', '1.00'),
 ('new', '00000000001', '2026-01-08', '2026-01-08', 'EA', '2.00'),
 ('not_yet_known', '00000000001', '2026-01-01', '2025-12-31', 'EA', None),
 ('stale', '00000000001', '2026-01-08', '2026-01-01', 'EA', None),
 ('duplicate', '00000000002', '2026-01-08', '2026-01-08', 'EA', None),
 ('conflict', '00000000003', '2026-01-08', '2026-01-08', 'EA', None),
 ('unknown', '99999999999', '2026-01-08', '2026-01-08', 'EA', None),
 ('unit', '00000000001', '2026-01-08', '2026-01-08', 'ML', None),
]
t = CoreTests(); t.setUp()
try:
    totals = {'naive': [0, 0, 0], 'guard': [0, 0, 0]}
    for name, ndc, service, known, unit, expected in cases:
        with closing(sqlite3.connect(t.db)) as c:
            r = c.execute('SELECT price FROM rate WHERE ndc=? ORDER BY as_of DESC,id ASC LIMIT 1', (ndc,)).fetchone()
        naive = r[0] if r else None
        result = core.lookup(t.db, {'ndc':ndc, 'effective_date':service, 'knowledge_date':known, 'unit':unit})
        guard = result.get('nadac_per_unit') if result['status'] == 'ok' else None
        print(name, 'label=', expected, 'naive=', naive, 'guard=', guard, 'status=', result['status'])
        for method, value in [('naive',naive), ('guard',guard)]:
            totals[method][0] += value is not None
            totals[method][1] += value is not None and value != expected
            totals[method][2] += value is None
    for method, (priced, errors, abstentions) in totals.items():
        print(method, 'cases=',len(cases), 'priced=',priced, 'wrong_prices=',errors, 'abstentions=',abstentions)
finally:
    t.tearDown()
