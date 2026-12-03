import unittest,os
from unittest.mock import patch
from types import SimpleNamespace as R
import strategy,providers,upstox_data
class V6(unittest.TestCase):
 def row(self):return R(close=100,open=99,low=98.7,high=100.5,atr=2,ema20=98,ema50=95,ema100=90,adx=22,rsi=58,macd=.2,prev_macd=.1,resistance=105,support=92,range_high=115,range_low=80,volume_ratio=1.2,old_res=105,old_sup=90,prev_low=98,prev_high=101,prev_close=99,two_close=98,two_low=97,two_high=99,bb_width=.04,prev_width=.04,bb_floor=.02)
 def test_no_breakout_required(self):
  r=self.row();s=strategy.decide(r,r);self.assertEqual(s['direction'],'LONG');self.assertAlmostEqual((s['target']-s['entry'])/(s['entry']-s['stop']),3)
 def test_invalid_data_wait(self):
  r=self.row();r.atr=0;self.assertEqual(strategy.decide(r,r)['direction'],'WAIT')
 def test_crypto_filter(self):
  self.assertTrue(providers.crypto_underlying({'symbol':'BTCUSD'}));self.assertFalse(providers.crypto_underlying({'symbol':'MSFTBUSD'}));self.assertFalse(providers.crypto_underlying({'symbol':'PAXGUSD'}))
 def test_upstox_quote(self):
  q={'timestamp':'2026-12-03T10:00:00+05:30','depth':{'buy':[{'price':99}],'sell':[{'price':100}]},'volume':100,'last_price':99.5};self.assertEqual(upstox_data.normalize(q)['bid'],99)
