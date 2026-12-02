import os,time,math,secrets
from functools import lru_cache
import requests,pandas as pd
from fastapi import FastAPI,HTTPException,Query,Depends
from fastapi.security import HTTPBasic,HTTPBasicCredentials
from fastapi.responses import FileResponse
from engine import indicators,signal,backtest
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None); security=HTTPBasic()
def auth(c:HTTPBasicCredentials=Depends(security)):
    expected=os.getenv('APP_PASSWORD','')
    if not expected or not secrets.compare_digest(c.password.encode(),expected.encode()): raise HTTPException(401,'Authentication required',headers={'WWW-Authenticate':'Basic'})
@app.get('/health')
def health(): return {'ok':True}
@app.get('/')
def home(_=Depends(auth)): return FileResponse('static/index.html')
@lru_cache(maxsize=256)
def fetch(provider,params,bucket):
    key=os.getenv('TWELVE_DATA_API_KEY' if provider=='td' else 'ALPHA_VANTAGE_API_KEY')
    if not key: raise HTTPException(503,'Market data API key not configured')
    url='https://api.twelvedata.com/time_series' if provider=='td' else 'https://www.alphavantage.co/query'
    try:
        r=requests.get(url,params={**dict(params),'apikey':key},timeout=12); r.raise_for_status(); data=r.json()
    except (requests.RequestException,ValueError): raise HTTPException(502,'Market data provider unavailable')
    if data.get('status')=='error' or any(k in data for k in ('Error Message','Note','Information')): raise HTTPException(502,'Provider rejected request: check symbol, entitlement or quota')
    return data

def bars(symbol,exchange,interval):
    params={'symbol':symbol,'interval':interval,'outputsize':400,'timezone':'UTC'}
    if exchange: params['exchange']=exchange
    raw=fetch('td',tuple(sorted(params.items())),int(time.time()/60))
    try:
        d=pd.DataFrame(raw['values']); d['datetime']=pd.to_datetime(d.datetime,utc=True); d=d.sort_values('datetime').drop_duplicates('datetime');
        for k in ('open','high','low','close','volume'): d[k]=pd.to_numeric(d[k],errors='coerce') if k in d else float('nan')
        d=d.dropna(subset=['open','high','low','close']); d=d[(d.low>0)&(d.high>=d.low)&(d.open.between(d.low,d.high))&(d.close.between(d.low,d.high))]
        # Always exclude newest candle, whose finality is not guaranteed.
        d=d.iloc[:-1]; assert len(d)>=120
    except (KeyError,ValueError,AttributeError,AssertionError): raise HTTPException(502,'Insufficient valid historical candles')
    return d,raw.get('meta',{})

def context(symbol,kind,exchange):
    news=[]; sentiment=None; fundamental=None; overview={}; warnings=[]
    if not os.getenv('ALPHA_VANTAGE_API_KEY'): return news,sentiment,fundamental,overview,['Optional news/fundamental key absent']
    # Alpha Vantage equity ticker mapping is only assumed for US exchanges.
    ticker=symbol if kind=='stock' and exchange in ('NASDAQ','NYSE','AMEX') else 'CRYPTO:'+symbol.split('/')[0] if kind=='crypto' else None
    try:
        params={'function':'NEWS_SENTIMENT','limit':30}
        if ticker: params['tickers']=ticker
        elif kind=='gold': params['topics']='economy_macro,economy_monetary'
        else: raise ValueError('No reliable news ticker mapping')
        raw=fetch('av',tuple(sorted(params.items())),int(time.time()/1800)); scores=[]
        for item in raw.get('feed',[]):
            stamp=pd.to_datetime(item.get('time_published'),format='%Y%m%dT%H%M%S',utc=True,errors='coerce')
            if pd.isna(stamp) or not 0<=(pd.Timestamp.now(tz='UTC')-stamp).total_seconds()<=86400*3: continue
            if ticker:
                matches=[x for x in item.get('ticker_sentiment',[]) if x.get('ticker')==ticker]
                if not matches: continue
                score=float(matches[0]['ticker_sentiment_score'])
            else: score=None # Macro headlines are context, not a gold directional signal.
            if score is not None and math.isfinite(score): scores.append(score)
            news.append({'title':item.get('title',''),'url':item.get('url',''),'time':str(stamp),'score':score})
        if scores: sentiment=sum(scores)/len(scores)
    except (HTTPException,ValueError,KeyError,TypeError): warnings.append('News unavailable or unsupported for this instrument')
    if kind=='stock' and ticker:
        try:
            raw=fetch('av',(('function','OVERVIEW'),('symbol',ticker)),int(time.time()/86400)); overview={k:raw.get(k) for k in ('Name','PERatio','ProfitMargin','QuarterlyRevenueGrowthYOY','ReturnOnEquityTTM','LatestQuarter')}; margin=float(overview['ProfitMargin']); growth=float(overview['QuarterlyRevenueGrowthYOY']); fundamental=1 if margin>0 and growth>0 else -1 if margin<0 and growth<0 else 0
        except (HTTPException,ValueError,TypeError): warnings.append('Equity fundamentals unavailable')
    return news,sentiment,fundamental,overview,warnings
@app.get('/api/analyze')
def analyze(symbol:str=Query('BTC/USD',pattern=r'^[A-Za-z0-9./:_-]{1,30}$'),exchange:str=Query('',max_length=30),kind:str=Query('crypto',pattern='^(crypto|stock|gold|forex)$'),interval:str=Query('15min',pattern='^(5min|15min|1h|1day)$'),_ = Depends(auth)):
    symbol=symbol.upper(); d,meta=bars(symbol,exchange,interval); hi,_=bars(symbol,exchange,{'5min':'15min','15min':'1h','1h':'1day','1day':'1week'}[interval]); news,sent,fund,overview,warnings=context(symbol,kind,exchange); s=signal(indicators(d).iloc[-1],indicators(hi).iloc[-1],sent,fund)
    age=(pd.Timestamp.now(tz='UTC')-d.datetime.iloc[-1]).total_seconds(); seconds={'5min':300,'15min':900,'1h':3600,'1day':86400}[interval]
    if age>seconds*3 or age<0: warnings.append('Candles stale or market closed; signal suppressed'); s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
    return {'symbol':symbol,'exchange':meta.get('exchange',exchange),'currency':meta.get('currency'),'as_of':str(d.datetime.iloc[-1]),'age_seconds':int(age),'data_status':'Provider REST snapshot; real-time entitlement not verified','signal':s,'news':news,'fundamentals':overview,'warnings':warnings,'backtest':backtest(d),'candles':[{'time':str(r.datetime),'close':float(r.close)} for r in d.tail(100).itertuples()]}
