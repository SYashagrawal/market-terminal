import unittest
import pandas as pd
from monitor import review
class MonitorTests(unittest.TestCase):
    def test_barriers(self):
        t={'direction':'LONG','actual':{'entry':100},'stop':95,'target':115}
        self.assertEqual(review(t,94)['action'],'EXIT');self.assertEqual(review(t,115)['action'],'EXIT');self.assertEqual(review(t,101)['action'],'UNAVAILABLE')
    def test_short(self):
        t={'direction':'SHORT','actual':{'entry':100},'stop':105,'target':85}
        self.assertEqual(review(t,106)['action'],'EXIT');self.assertEqual(review(t,85)['action'],'EXIT')
    def test_hold_reverse(self):
        t={'direction':'LONG','actual':{'entry':100},'stop':95,'target':115}
        d=pd.DataFrame([dict(close=105,ema20=103,ema50=101,macd=1,rsi=60,support=99,resistance=110)]*2)
        self.assertEqual(review(t,105,d,d)['action'],'HOLD')
        d.loc[:,['close','ema20','ema50','macd','rsi']]=[98,101,103,-1,40]
        self.assertEqual(review(t,98,d,d)['action'],'EXIT')
