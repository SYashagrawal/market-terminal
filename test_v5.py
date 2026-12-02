import unittest, tempfile, os
from unittest.mock import patch
import alerts,scanner
class V5(unittest.TestCase):
    def test_dedup(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'JOURNAL_PATH':d+'/j.db','TELEGRAM_BOT_TOKEN':'fake','TELEGRAM_CHAT_ID':'1'}),patch('alerts.send',return_value=True) as send:
            self.assertEqual(alerts.notify('x','message'),'sent');self.assertEqual(alerts.notify('x','message'),'already sent');send.assert_called_once()
    def test_full_scan_reasons(self):
        rows=[{'symbol':str(i),'exchange':'DELTA'} for i in range(35)]
        with patch.dict(os.environ,{'SCAN_MAX_PER_MARKET':'0'}),patch('scanner.prefilter',return_value=(rows,[(1000000,p) for p in rows],0)),patch('scanner.journal.list_rows',return_value=[]),patch('scanner.time.sleep'):
            scanner.run('crypto','15min',lambda *a,**k:{'signal':{'direction':'WAIT','failed':['ADX']}})
            s=scanner.status();self.assertEqual(s['progress']['crypto']['checked'],35);self.assertEqual(s['rejections']['ADX'],35)
    def test_net_ratio(self):
        s={'direction':'LONG','entry':100,'stop':98,'target':106,'votes':{}}
        scanner.extra_gates(s,{'bid':99.99,'ask':100.01,'funding_rate':'0'},'crypto');self.assertLess(s['net_reward_risk'],3)
