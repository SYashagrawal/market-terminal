import unittest,tempfile,os,time
from types import SimpleNamespace as R
from unittest.mock import patch
import pandas as pd
from engine import strict_signal
import journal
class V2(unittest.TestCase):
 def row(self):return R(close=100,atr=2,ema20=96,ema50=90,ema100=80,adx=30,rsi=60,macd=1,resistance=99,support=80,volume_ratio=2,range_high=99,range_low=70)
 def test_ratio(self):
  r=self.row();s=strict_signal(r,r,.2,None,'crypto',.5);self.assertEqual(s['direction'],'LONG');self.assertAlmostEqual((s['target']-s['entry'])/(s['entry']-s['stop']),3)
 def test_wait(self):
  r=self.row();r.volume_ratio=1;self.assertEqual(strict_signal(r,r,.2)['direction'],'WAIT')
 def test_journal(self):
  with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'JOURNAL_PATH':tmp+'/j.db'}):
   r=self.row();s=strict_signal(r,r,.2);id=journal.record('crypto','BTCUSD','DELTA','5min',s,'x');self.assertEqual(id,journal.record('crypto','BTCUSD','DELTA','5min',s,'x'));self.assertEqual(len(journal.list_rows()),1)
   now=time.time();d=pd.DataFrame([dict(datetime=pd.Timestamp(now+1,unit='s',tz='UTC'),open=100,low=99,high=101,close=100),dict(datetime=pd.Timestamp(now+301,unit='s',tz='UTC'),open=100,low=99,high=110,close=109)]);journal.advance('crypto','BTCUSD','DELTA','5min',d,300);self.assertEqual(journal.list_rows()[0]['status'],'TARGET');self.assertEqual(journal.actual(id,101,109,'test')['actual']['source'],'MANUAL_UNVERIFIED')
if __name__=='__main__':unittest.main()
