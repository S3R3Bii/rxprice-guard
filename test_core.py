import json, tempfile, unittest
from pathlib import Path
import core

def row(ndc, asof, price, unit='EA'):
    return {'ndc':ndc,'ndc_description':'Synthetic','effective_date':asof,'as_of_date':asof,'nadac_per_unit':price,'pricing_unit':unit}

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.p = Path(self.temp.name)
        self.db = self.p/'test.sqlite'
        self.first = [row('00000000001','2026-01-01','1.00')]
        self.second = [row('00000000001','2026-01-08','2.00'),row('00000000002','2026-01-08','3.00'),row('00000000002','2026-01-08','3.00'),row('00000000003','2026-01-08','4.00'),row('00000000003','2026-01-08','5.00')]
        self.load(self.first,'2026-01-01',True,'a.json')
        self.load(self.second,'2026-01-08',True,'b.json')
    def tearDown(self):
        self.temp.cleanup()
    def load(self, rows, observed, complete, name):
        f=self.p/name
        f.write_text(json.dumps({'results':rows}),encoding='utf-8')
        return core.ingest(self.db,f,observed,complete,kind='synthetic')
    def query(self, ndc='00000000001', service='2026-01-08', known='2026-01-08', unit='EA'):
        return core.lookup(self.db,{'ndc':ndc,'effective_date':service,'knowledge_date':known,'unit':unit})
    def test_history_and_leading_zero(self):
        old=self.query(service='2026-01-01')
        new=self.query()
        self.assertEqual((old['status'],old['nadac_per_unit']),('ok','1.00'))
        self.assertEqual((new['status'],new['nadac_per_unit']),('ok','2.00'))
        self.assertEqual(new['ndc'],'00000000001')
    def test_no_lookahead_and_stale(self):
        self.assertEqual(self.query(known='2025-12-31')['status'],'unavailable')
        self.assertEqual(self.query(service='2026-01-08',known='2026-01-01')['status'],'stale')
    def test_duplicate_conflict_unknown_unit(self):
        self.assertEqual(self.query(ndc='00000000002')['status'],'duplicate')
        self.assertEqual(self.query(ndc='00000000003')['status'],'conflict')
        self.assertEqual(self.query(ndc='99999999999')['status'],'unmatched_or_uncovered')
        self.assertEqual(self.query(unit='ML')['status'],'unit_mismatch')
    def test_bad_requests(self):
        for value in ('1 OR 1=1','0000000000x',1):
            with self.assertRaises(ValueError): self.query(ndc=value)
        with self.assertRaises(ValueError): core.lookup(self.db,{'ndc':'00000000001','effective_date':'2026-01-08','knowledge_date':'2026-01-08','unit':'EA','sql':'select'})
        with self.assertRaises(ValueError): self.query(service='2026-02-30')
    def test_ingestion_failure_and_recovery(self):
        with self.assertRaises(ValueError): self.load([row('00000000004','2026-01-08',None)],'2026-01-08',True,'bad.json')
        self.assertEqual(self.query()['nadac_per_unit'],'2.00')
        self.assertEqual(self.load(self.second,'2026-01-08',True,'b.json')['status'],'already_ingested')
    def test_partial(self):
        db=self.p/'partial.sqlite'
        core.ingest(db,self.p/'a.json','2026-01-01',False,kind='synthetic')
        r=core.lookup(db,{'ndc':'00000000001','effective_date':'2026-01-01','knowledge_date':'2026-01-01','unit':'EA'})
        self.assertEqual(r['status'],'partial_evidence')
        self.assertNotIn('nadac_per_unit',r)
    def test_explanation_gate(self):
        r=self.query()
        facts={'ndc':r['ndc'],'price':r['nadac_per_unit'],'unit':r['unit'],'citation':r['source_sha256']}
        self.assertEqual(core.explain(r,facts)['status'],'supported')
        bad=dict(facts,price='999')
        self.assertEqual(core.explain(r,bad)['status'],'abstain')
        bad=dict(facts); bad.pop('citation')
        self.assertEqual(core.explain(r,bad)['status'],'abstain')
        self.assertEqual(core.explain({'status':'conflict'},facts)['status'],'abstain')

if __name__ == '__main__': unittest.main()
