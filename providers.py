import os,time,io,threading
from functools import lru_cache
import requests,pandas as pd
import upstox_data as up
from fastapi import HTTPException
DELTA='https://api.india.delta.exchange/v2'; KITE='https://api.kite.trade'; TD='https://api.twelvedata.com'
SECONDS={'1min':60,'4h':14400,'5min':300,'15min':900,'1h':3600,'1day':86400}
_rate_lock=threading.Lock()
_last={}
def get(url,params=None,headers=None,csv=False):
    if url.startswith(KITE):
        group='quote' if url==KITE+'/quote' else 'history' if '/historical/' in url else 'other'
        with _rate_lock:
            time.sleep(max(0, _last.get(group,0)+({'quote':1.05,'history':.36,'other':.1}[group])-time.monotonic()))
            _last[group]=time.monotonic()
    try:
        r=requests.get(url,params=params,headers=headers,timeout=15); r.raise_for_status()
        if csv:return r.text
        d=r.json()
        if d.get('success') is False or d.get('status')=='error':raise ValueError()
        return d
    except (requests.RequestException,ValueError):raise HTTPException(502,'Provider unavailable or entitlement/token/quota invalid')
def kite_headers():
    key=os.getenv('KITE_API_KEY'); token=os.getenv('KITE_ACCESS_TOKEN')
    if not key or not token:raise HTTPException(503,'Set KITE_API_KEY and KITE_ACCESS_TOKEN')
    return {'X-Kite-Version':'3','Authorization':f'token {key}:{token}'}
CRYPTO_BASES=set('BTC ETH SOL XRP BNB ADA DOGE AVAX LTC BCH DOT LINK UNI NEAR INJ SUI TIA ARB OP AAVE TRX XMR ZEC ETC FIL ATOM HBAR XLM ALGO ICP TON HYPE TAO PEPE 1000PEPE 1000SHIB 1000BONK 1000FLOKI WIF FARTCOIN PENGU ENA JUP DYDX RUNE GALA SAND MANA APT POL SEI WLD ONDO CRV COMP MKR LDO IMX STX QNT KSM FET AR GRT SNX SUSHI ZK STRK PYTH ORDI BERA PUMP BONK SHIB FLOKI DASH EOS ZRO PENDLE RAY JTO'.split())
def crypto_underlying(p):
    allowed=CRYPTO_BASES|set(os.getenv('CRYPTO_EXTRA_BASES','').upper().replace(',',' ').split())
    sym=p.get('symbol','');base=sym[:-3] if sym.endswith('USD') else ''
    return base in allowed
@lru_cache(maxsize=16)
def catalog(kind,bucket):
    out=[]
    if kind=='crypto':
        after=None; seen=set()
        while True:
            raw=get(DELTA+'/products',{'page_size':100,'contract_types':'perpetual_futures',**({'after':after} if after else {})})
            for p in raw['result']:
                if p.get('state')=='live' and p.get('contract_type')=='perpetual_futures' and crypto_underlying(p):out.append(dict(symbol=p['symbol'],name=p.get('description',p['symbol']),exchange='DELTA',type=p.get('contract_type',''),tick=p.get('tick_size'),contract=p.get('contract_value')))
            after=(raw.get('meta') or {}).get('after')
            if not after:break
            if after in seen:raise HTTPException(502,'Repeated catalog cursor')
            seen.add(after)
    elif kind=='stock':
        if up.enabled():return sorted(up.catalog(bucket),key=lambda x:(x['symbol'],x['exchange']))
        d=pd.read_csv(io.StringIO(get(KITE+'/instruments',headers=kite_headers(),csv=True))).fillna('')
        for p in d.to_dict('records'):
            if p['exchange'] in ('NSE','BSE') and p['instrument_type']=='EQ':out.append(dict(symbol=p['tradingsymbol'],name=p['name'],exchange=p['exchange'],type=p['instrument_type'],token=int(p['instrument_token']),tick=p['tick_size'],lot=p['lot_size']))
    else:
        endpoint='forex_pairs' if kind=='forex' else 'commodities'
        raw=get(TD+'/'+endpoint,{'apikey':os.getenv('TWELVE_DATA_API_KEY','')})
        for p in raw['data']:
            if kind=='gold' and not ('gold' in str(p).lower() or 'XAU' in p['symbol']):continue
            out.append(dict(symbol=p['symbol'],name=p.get('name',p.get('currency_base',p['symbol'])),exchange='',type=kind))
    return sorted(out,key=lambda x:(x['symbol'],x['exchange']))
def instrument(kind,symbol,exchange):
    rows=catalog(kind,int(time.time()/3600)); matches=[p for p in rows if p['symbol']==symbol and p['exchange']==exchange]
    if not matches:raise HTTPException(404,'Instrument not in current provider catalog')
    return matches[0]
@lru_cache(maxsize=512)
def native_bars(kind,symbol,exchange,interval,bucket):
    p=instrument(kind,symbol,exchange); sec=SECONDS[interval]; now=int(time.time())
    if kind=='crypto':
        if p['type']!='perpetual_futures':raise HTTPException(422,'Analysis supports linear perpetual futures only; other products listed for discovery')
        raw=get(DELTA+'/history/candles',{'symbol':symbol,'resolution':{'1min':'1m','4h':'4h','5min':'5m','15min':'15m','1h':'1h','1day':'1d'}[interval],'start':now-sec*450,'end':now})
        d=pd.DataFrame(raw['result']); d['datetime']=pd.to_datetime(d.time,unit='s',utc=True)
    elif up.enabled():
        d=up.candles(p,interval)
    else:
        end=pd.Timestamp.now(tz='Asia/Kolkata'); start=end-pd.Timedelta(days={'5min':30,'15min':60,'1h':90,'1day':700}[interval]); iv={'5min':'5minute','15min':'15minute','1h':'60minute','1day':'day'}[interval]
        if p['type']!='EQ':raise HTTPException(422,'Indian analysis supports cash equities only; derivatives listed for discovery')
        raw=get(KITE+f'/instruments/historical/{p["token"]}/{iv}',{'from':start.strftime('%Y-%m-%d %H:%M:%S'),'to':end.strftime('%Y-%m-%d %H:%M:%S')},kite_headers())
        d=pd.DataFrame([r[:6] for r in raw['data']['candles']],columns=['datetime','open','high','low','close','volume']); d['datetime']=pd.to_datetime(d.datetime,utc=True)
    for k in ['open','high','low','close','volume']:d[k]=pd.to_numeric(d[k],errors='coerce')
    d=d.dropna(subset=['datetime','open','high','low','close']).sort_values('datetime').drop_duplicates('datetime'); d=d[(d.low>0)&(d.high>=d.low)&d.open.between(d.low,d.high)&d.close.between(d.low,d.high)]
    d=d[d.datetime+pd.Timedelta(seconds=sec)<=pd.Timestamp.now(tz='UTC')].tail(400)
    if len(d)<120:raise HTTPException(502,'Insufficient completed candles')
    return d,{'exchange':exchange,'currency':'USD' if kind=='crypto' else 'INR'}

def quote(kind,symbol,exchange):
    if kind=='crypto':
        r=get(DELTA+'/tickers/'+symbol)['result']; q=r['quotes']; stamp=float(r['timestamp']); stamp=stamp/1e6 if stamp>1e14 else stamp/1000 if stamp>1e11 else stamp
        return {'bid':float(q['best_bid']),'ask':float(q['best_ask']),'timestamp':stamp,'open_interest':r.get('oi'),'mark_price':r.get('mark_price'),'funding_rate':r.get('funding_rate')}
    if kind=='stock':
        if up.enabled():
            p=instrument(kind,symbol,exchange);return up.normalize(up.quotes([p])[p['token']])
        key=exchange+':'+symbol; r=get(KITE+'/quote',{'i':key},kite_headers())['data'][key]; t=pd.Timestamp(r['timestamp']); t=t.tz_localize('Asia/Kolkata') if t.tzinfo is None else t
        return {'bid':float(r['depth']['buy'][0]['price']),'ask':float(r['depth']['sell'][0]['price']),'timestamp':t.timestamp()}
    return None
