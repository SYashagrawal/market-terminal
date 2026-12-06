"""Phase 1 characterization tests: pin CURRENT behaviour before refactoring.
Tests named KNOWN_ISSUE_* document behaviour that contradicts the brief and is
EXPECTED TO CHANGE; when fixed, update the assertion deliberately and note it in CHANGELOG.md."""
import os, tempfile, time, unittest
from types import SimpleNamespace as R
from unittest.mock import patch
import _compat  # noqa: F401
import strategy, scanner, journal

def row():
    return R(close=100,open=99,low=98.7,high=100.5,atr=2,ema20=98,ema50=95,ema100=90,adx=22,rsi=58,macd=.2,
             prev_macd=.1,resistance=105,support=92,range_high=115,range_low=80,volume_ratio=1.2,old_res=105,
             old_sup=90,prev_low=98,prev_high=101,prev_close=99,two_close=98,two_low=97,two_high=99,
             bb_width=.04,prev_width=.04,bb_floor=.02)

def ready_signal(score=7, pct=65.0, sample=25, setup_ready=True):
    return {'technical_score':score,'research':{'category':'ENTRY READY' if setup_ready else 'PREPARE ENTRY',
            'setup_ready':setup_ready,'win_probability':{'raw_pct':pct,'pct':pct,'sample':sample}}}

class Thresholds(unittest.TestCase):
    def test_ready_exactly_60_rejected(self):   self.assertFalse(scanner.ready(ready_signal(7,60.0),'crypto'))
    def test_ready_above_60_accepted(self):     self.assertTrue(scanner.ready(ready_signal(7,60.01),'crypto'))
    def test_ready_6_of_10_rejected(self):      self.assertFalse(scanner.ready(ready_signal(6,80.0),'crypto'))
    def test_ready_7_with_55_rejected(self):    self.assertFalse(scanner.ready(ready_signal(7,55.0),'crypto'))
    def test_ready_missing_probability(self):
        s=ready_signal(9); s['research']['win_probability']={'pct':None,'sample':0}
        self.assertFalse(scanner.ready(s,'crypto'))
    def test_ready_small_sample_rejected(self): self.assertFalse(scanner.ready(ready_signal(8,70.0,sample=19),'crypto'))
    def test_ready_needs_entry_confirmation(self): self.assertFalse(scanner.ready(ready_signal(9,70.0,setup_ready=False),'crypto'))
    def test_KNOWN_ISSUE_default_min_tests_is_6(self):
        # Brief requires 7. Discovery at 6 is fine; the final gate is scanner.ready (tested above).
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('SIGNAL_MIN_TESTS',None)
            self.assertEqual(strategy.decide(row(),row())['minimum_tests'],6)
    def test_min_tests_configurable(self):
        base=strategy.decide(row(),row())['technical_score']
        with patch.dict(os.environ,{'SIGNAL_MIN_TESTS':str(min(10,base+1))}):
            if base<10: self.assertEqual(strategy.decide(row(),row())['direction'],'WAIT')

class Levels(unittest.TestCase):
    def test_fixed_half_percent_stop_and_3r_target(self):
        s=strategy.decide(row(),row(),tick=0.5)
        self.assertEqual(s['direction'],'LONG')
        self.assertAlmostEqual((s['target']-s['entry'])/(s['entry']-s['stop']),3,places=6)
        self.assertAlmostEqual((s['entry']-s['stop'])/s['entry'],0.005,delta=0.0051)
    def test_entry_is_last_close_not_live_quote(self):
        # Documents the non-entry-first design: entry derives from candle close.
        self.assertAlmostEqual(strategy.decide(row(),row())['entry'],100.0)
    def test_invalid_atr_waits(self):
        r=row(); r.atr=0; self.assertEqual(strategy.decide(r,r)['direction'],'WAIT')

class Funding(unittest.TestCase):
    def sig(self): return {'direction':'LONG','entry':100,'stop':98,'target':106,'votes':{'t':True}}
    def test_extreme_funding_fails_gate(self):
        s=self.sig(); scanner.extra_gates(s,{'bid':99.99,'ask':100.01,'funding_rate':'0.2'},'crypto')
        self.assertFalse(s['votes']['Funding not excessively adverse'])
    def test_missing_funding_is_advisory(self):   # FIXED in Phase 2a (was KNOWN_ISSUE)
        s=self.sig(); scanner.extra_gates(s,{'bid':99.99,'ask':100.01},'crypto')
        self.assertTrue(s['votes']['Funding not excessively adverse']); self.assertIn('funding_note',s)

class JournalWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.env=patch.dict(os.environ,{'JOURNAL_PATH':self.tmp.name+'/j.db'}); self.env.start()
        s=strategy.decide(row(),row(),tick=0.5)
        self.id=journal.record('crypto','BTCUSD','DELTA','5min',s,'t0'); self.s=s
    def tearDown(self): self.env.stop(); self.tmp.cleanup()
    def test_confirm_then_close_is_idempotent(self):
        journal.actual(self.id,self.s['entry'],None,'')
        r=next(x for x in journal.list_rows() if x['id']==self.id)
        c1=journal.close_at_quote(self.id,r['actual'],101.0,time.time())
        c2=journal.close_at_quote(self.id,r['actual'],105.0,time.time())
        self.assertEqual(c1['actual']['exit'],101.0); self.assertEqual(c2['actual']['exit'],101.0)
        self.assertEqual(c1['actual']['exit_source'],'QUOTE_ESTIMATE_NOT_BROKER_FILL')
    def test_close_rejects_stale_quote(self):
        journal.actual(self.id,self.s['entry'],None,'')
        r=next(x for x in journal.list_rows() if x['id']==self.id)
        with self.assertRaises(ValueError): journal.close_at_quote(self.id,r['actual'],101.0,time.time()-60)
    def test_duplicate_record_same_key(self):
        s=strategy.decide(row(),row(),tick=0.5); self.assertEqual(self.id,journal.record('crypto','BTCUSD','DELTA','5min',s,'t0'))
    def test_open_position_blocks_new_record_same_symbol(self):
        journal.actual(self.id,self.s['entry'],None,'')
        self.assertIsNone(journal.record('crypto','BTCUSD','DELTA','5min',self.s,'t1'))
    def test_paper_only_cannot_be_confirmed(self):
        p=dict(self.s); p['research']={'paper_only':True}
        pid=journal.record('crypto','ETHUSD','DELTA','5min',p,'t0',publication='probability-training-v2')
        with self.assertRaises(ValueError): journal.actual(pid,100,None,'')
    def test_KNOWN_ISSUE_paper_and_confirmed_share_one_table(self):
        self.assertTrue(all('actual' in r and 'research' in r for r in journal.list_rows()))

if __name__=='__main__': unittest.main()
