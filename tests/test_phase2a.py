import os, tempfile, time, unittest
from unittest.mock import patch
import _compat  # noqa: F401
import journal, scanner, security, strategy
from test_characterization import row

class Security(unittest.TestCase):
    H='app.onrender.com'
    def test_get_always_allowed(self): self.assertTrue(security.request_allowed('GET',{'origin':'https://evil.com'},self.H))
    def test_same_origin_post(self):   self.assertTrue(security.request_allowed('POST',{'origin':'https://app.onrender.com'},self.H))
    def test_cross_origin_post_blocked(self): self.assertFalse(security.request_allowed('POST',{'origin':'https://evil.com'},self.H))
    def test_null_origin_blocked(self): self.assertFalse(security.request_allowed('POST',{'origin':'null'},self.H))
    def test_referer_fallback(self):
        self.assertFalse(security.request_allowed('POST',{'referer':'https://evil.com/x'},self.H))
        self.assertTrue(security.request_allowed('POST',{'referer':'https://app.onrender.com/x'},self.H))
    def test_non_browser_client_allowed(self): self.assertTrue(security.request_allowed('POST',{},self.H))
    def test_allowed_origins_env(self):
        with patch.dict(os.environ,{'ALLOWED_ORIGINS':'my.domain.com'}): self.assertTrue(security.request_allowed('POST',{'origin':'https://my.domain.com'},self.H))

class JournalLookups(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.env=patch.dict(os.environ,{'JOURNAL_PATH':self.tmp.name+'/j.db'}); self.env.start()
        self.s=strategy.decide(row(),row(),tick=0.5)
        self.a=journal.record('crypto','BTCUSD','DELTA','5min',self.s,'t0')       # will be confirmed
        self.b=journal.record('crypto','ETHUSD','DELTA','5min',self.s,'t0')       # hypothetical only
        journal.actual(self.a,self.s['entry'],None,'')
    def tearDown(self): self.env.stop(); self.tmp.cleanup()
    def test_get_row(self):
        self.assertEqual(journal.get_row(self.a)['symbol'],'BTCUSD'); self.assertIsNone(journal.get_row('nope'))
    def test_open_rows_only_confirmed_unclosed(self):
        self.assertEqual([r['id'] for r in journal.open_rows()],[self.a])
        r=journal.get_row(self.a); journal.close_at_quote(self.a,r['actual'],101.0,time.time())
        self.assertEqual(journal.open_rows(),[])
    def test_excursion_persists_and_tracks_extremes(self):
        journal.update_excursion(self.a,0.8); journal.update_excursion(self.a,0.3); journal.update_excursion(self.a,-0.4)
        m=journal.get_row(self.a)['mfe']; self.assertEqual((m['peak_move'],m['trough_move']),(0.8,-0.4))
    def test_excursion_does_not_break_close(self):
        journal.update_excursion(self.a,0.5); r=journal.get_row(self.a)
        self.assertEqual(journal.close_at_quote(self.a,r['actual'],101.0,time.time())['actual']['exit'],101.0)
    def test_excursion_rejects_nan(self): self.assertIsNone(journal.update_excursion(self.a,float('nan')))

class PrefilterSpread(unittest.TestCase):
    def test_extreme_spread_crypto_excluded_normal_kept(self):
        rows=[{'symbol':'BTCUSD','exchange':'DELTA'},{'symbol':'ETHUSD','exchange':'DELTA'}]
        t=time.time(); ticks=[{'symbol':'BTCUSD','quotes':{'best_bid':'100','best_ask':'100.05'},'turnover_usd':1e6,'timestamp':t},
                              {'symbol':'ETHUSD','quotes':{'best_bid':'100','best_ask':'110'},'turnover_usd':1e6,'timestamp':t}]
        with patch('scanner.catalog',return_value=rows),patch('scanner.get',return_value={'result':ticks}):
            self.assertEqual([p['symbol'] for _,p in scanner.prefilter('crypto')[1]],['BTCUSD'])
if __name__=='__main__': unittest.main()
