import unittest
import numpy as np,pandas as pd
from engine import indicators,signal,backtest
class EngineTest(unittest.TestCase):
 def test_trend(self):
  c=np.linspace(100,200,400); d=pd.DataFrame(dict(open=c,close=c,high=c+1,low=c-1,volume=100)); x=indicators(d); s=signal(x.iloc[-1],x.iloc[-1]); self.assertEqual(s['direction'],'LONG'); self.assertLess(s['stop'],s['entry']); self.assertGreater(s['target'],s['entry']); self.assertIn('trades',backtest(d))
 def test_flat(self):
  d=pd.DataFrame(dict(open=[100]*200,close=[100]*200,high=[100]*200,low=[100]*200,volume=[0]*200)); self.assertEqual(signal(indicators(d).iloc[-1])['direction'],'WAIT')
if __name__=='__main__':unittest.main()
