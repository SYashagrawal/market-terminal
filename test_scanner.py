import unittest,time
from unittest.mock import patch
import scanner,providers
class ScannerTests(unittest.TestCase):
    def test_perpetual_only(self):
        providers.catalog.cache_clear()
        rows=[{'symbol':s,'state':'live','contract_type':t} for s,t in [('BTCUSD','perpetual_futures'),('C-BTC','call_options'),('P-BTC','put_options'),('F-BTC','futures')]]
        with patch('providers.get',return_value={'result':rows}):
            self.assertEqual([x['symbol'] for x in providers.catalog('crypto',123)],['BTCUSD'])
        providers.catalog.cache_clear()
    def test_cost_and_funding(self):
        def signal():return {'direction':'LONG','entry':100,'stop':98,'target':106,'votes':{'trend':True}}
        s=signal();scanner.extra_gates(s,{'bid':99.99,'ask':100.01,'funding_rate':'0.01'},'crypto');self.assertEqual(s['direction'],'LONG')
        # Funding is advisory for crypto: extreme adverse funding fails its gate (direction kept); missing/invalid funding is only a note.
        s=signal();scanner.extra_gates(s,{'bid':99.99,'ask':100.01,'funding_rate':'0.2'},'crypto');self.assertFalse(s['votes']['Funding not excessively adverse'])
        s=signal();scanner.extra_gates(s,{'bid':99.99,'ask':100.01,'funding_rate':'invalid'},'crypto');self.assertTrue(s['votes']['Funding not excessively adverse']);self.assertIn('funding_note',s)
    def test_prefilter(self):
        rows=[{'symbol':'BTCUSD','exchange':'DELTA'},{'symbol':'ETHUSD','exchange':'DELTA'}]
        ticks=[{'symbol':'BTCUSD','quotes':{'best_bid':'100','best_ask':'100.01'},'turnover_usd':1000000,'timestamp':time.time()},{'symbol':'ETHUSD','quotes':{'best_bid':'100','best_ask':'110'},'turnover_usd':1000000,'timestamp':time.time()}]
        with patch('scanner.catalog',return_value=rows),patch('scanner.get',return_value={'result':ticks}):
            self.assertEqual([p['symbol'] for _,p in scanner.prefilter('crypto')[1]],['BTCUSD'])
    def test_no_trade(self):
        p={'symbol':'BTCUSD','exchange':'DELTA'}
        with patch('scanner.prefilter',return_value=([p],[(1000000,p)],0)),patch('scanner.journal.list_rows',return_value=[]),patch('scanner.journal.record') as rec:
            scanner.update(results=[]);scanner.run('crypto','15min',lambda *a,**k:{'signal':{'direction':'WAIT'}})
            self.assertEqual(scanner.status()['results'],[]);rec.assert_not_called()
if __name__=='__main__':unittest.main()
