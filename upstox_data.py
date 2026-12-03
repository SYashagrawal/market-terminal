import os, gzip,json,time
from functools import lru_cache
from urllib.parse import quote as urlquote
import requests,pandas as pd
from fastapi import HTTPException
BASE='https://api.upstox.com'
def enabled():return bool(os.getenv('UPSTOX_ACCESS_TOKEN','').strip())
def request(path,params=None):
    if not enabled():raise HTTPException(503,'Set UPSTOX_ACCESS_TOKEN')
    try:
        time.sleep(.25); r=requests.get(BASE+path,params=params,headers={'Authorization':'Bearer '+os.environ['UPSTOX_ACCESS_TOKEN'].strip(),'Accept':'application/json'},timeout=15)
        if not r.ok:raise HTTPException(502,f'Upstox HTTP {r.status_code}')
        data=r.json();return data['data']
    except (requests.RequestException,ValueError,KeyError):raise HTTPException(502,'Upstox data unavailable')
@lru_cache(maxsize=4)
def catalog(bucket):
    try:
        r=requests.get('https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz',timeout=30);r.raise_for_status(); data=json.loads(gzip.decompress(r.content))
        return [dict(symbol=p['trading_symbol'],name=p.get('name',''),exchange=p['exchange'],type='EQ',token=p['instrument_key'],tick=float(p['tick_size'])/100,lot=p.get('lot_size',1)) for p in data if p.get('segment') in ('NSE_EQ','BSE_EQ') and p.get('instrument_type')=='EQ' and p.get('tick_size')]
    except (requests.RequestException,ValueError,KeyError,OSError):raise HTTPException(502,'Upstox instrument catalog unavailable')
def quotes(rows):
    out={};keys=[p['token'] for p in rows]
    for i in range(0,len(keys),500):
        q=request('/v2/market-quote/quotes',{'instrument_key':','.join(keys[i:i+500])});out.update({v['instrument_token']:v for v in q.values() if v.get('instrument_token')})
    return out
def normalize(q):
    t=pd.Timestamp(q['timestamp']);t=t.tz_localize('Asia/Kolkata') if t.tzinfo is None else t
    return dict(bid=float(q['depth']['buy'][0]['price']),ask=float(q['depth']['sell'][0]['price']),timestamp=t.timestamp(),volume=float(q.get('volume',0)),last_price=float(q.get('last_price',0)))
def candles(p,interval):
    end=pd.Timestamp.now(tz='Asia/Kolkata'); unit,n,days={'5min':('minutes',5,25),'15min':('minutes',15,25),'1h':('hours',1,65),'1day':('days',1,700)}[interval]; start=end-pd.Timedelta(days=days); key=urlquote(p['token'],safe=''); base=f'/v3/historical-candle/{key}/{unit}/{n}'
    data=request(base+f'/{end:%Y-%m-%d}/{start:%Y-%m-%d}')['candles']
    if interval!='1day':data+=request(f'/v3/historical-candle/intraday/{key}/{unit}/{n}')['candles']
    d=pd.DataFrame([r[:6] for r in data],columns=['datetime','open','high','low','close','volume']);d['datetime']=pd.to_datetime(d.datetime,utc=True);return d
