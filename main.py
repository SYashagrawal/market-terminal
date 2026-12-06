import os,time,math,secrets
from functools import lru_cache
import requests,pandas as pd
from fastapi import FastAPI,HTTPException,Query,Depends
from fastapi.security import HTTPBasic,HTTPBasicCredentials
from fastapi.responses import FileResponse
from engine import indicators,strict_indicators,strict_signal,backtest
from providers import catalog,instrument,native_bars,SECONDS,quote
import journal
from security import request_allowed
from fastapi.responses import JSONResponse
import intelligence
from strategy import features,decide,simulate
from research_plus import entry_plan, enrich, optional_frames
import entry_quality
from pydantic import BaseModel,Field
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None); security=HTTPBasic()
def auth(c:HTTPBasicCredentials=Depends(security)):
    expected=os.getenv('APP_PASSWORD','')
    if not expected or not secrets.compare_digest(c.password.encode(),expected.encode()): raise HTTPException(401,'Authentication required',headers={'WWW-Authenticate':'Basic'})
@app.middleware('http')
async def no_cache(request,call_next):
    response=await call_next(request)
    if request.url.path.startswith('/api/'):response.headers['Cache-Control']='no-store'
    return response
@app.middleware('http')
async def same_origin_guard(request,call_next):
    host=request.headers.get('x-forwarded-host') or request.headers.get('host','')
    if not request_allowed(request.method,{k.lower():v for k,v in request.headers.items()},host.split(',')[0].strip()):
        return JSONResponse({'detail':'Cross-site request blocked'},status_code=403)
    return await call_next(request)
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
@app.get('/api/symbols')
def symbols(kind:str=Query(pattern='^(crypto|stock|gold|forex)$'),_=Depends(auth)):
    return catalog(kind,int(time.time()/3600))

def market_bars(kind,symbol,exchange,interval):
    if kind in ('crypto','stock'):return native_bars(kind,symbol,exchange,interval,int(time.time()/60))
    return bars(symbol,exchange,interval)

@app.get('/api/analyze')
def analyze(symbol:str=Query('BTCUSD',pattern=r'^[A-Za-z0-9./:_&-]{1,80}$'),exchange:str=Query('',max_length=30),kind:str=Query('crypto',pattern='^(crypto|stock|gold|forex)$'),interval:str=Query('15min',pattern='^(5min|15min|1h|1day)$'),_ = Depends(auth)):
    return evaluate(symbol,exchange,kind,interval)

def evaluate(symbol,exchange,kind,interval,record=True,include_context=True,entry_interval=None):
    if entry_interval is not None and (kind!='crypto' or interval!='15min' or entry_interval not in ('1min','5min') or record):raise ValueError('Early entry is scanner-only, with 15min position management')
    analysis_interval=entry_interval or interval
    symbol=symbol.upper(); p=instrument(kind,symbol,exchange); d,meta=market_bars(kind,symbol,exchange,analysis_interval); hi,_=market_bars(kind,symbol,exchange,{'5min':'15min','15min':'1h','1h':'1day','1day':'1day'}[interval]); news,sent,fund,overview,warnings=context(symbol[:-3]+'/USD' if kind=='crypto' and symbol.endswith('USD') else symbol,kind,exchange) if include_context else ([],None,None,{},[])
    s=decide(features(d).iloc[-1],features(hi).iloc[-1],sent,fund,kind,p.get('tick'))
    age=(pd.Timestamp.now(tz='UTC')-d.datetime.iloc[-1]).total_seconds(); seconds=SECONDS[analysis_interval]
    # No daily signal without independent higher timeframe; no missing-context signal.
    hi_seconds=SECONDS[{'5min':'15min','15min':'1h','1h':'1day','1day':'1day'}[interval]]; hi_age=(pd.Timestamp.now(tz='UTC')-hi.datetime.iloc[-1]).total_seconds()
    if age>seconds*2.2 or age<seconds or not hi_seconds<=hi_age<=2.2*hi_seconds or interval=='1day':
        s['votes']['Fresh completed candles']=False; s['failed'].append('Fresh completed candles'); warnings.append('Signal suppressed: stale/incomplete data or daily higher timeframe unavailable' ); s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
    setup=None
    if entry_interval=='5min':optional_frames(symbol,exchange,market_bars,('1min',))
    if entry_interval and s['direction']!='WAIT':
        # The faster entry uses the original one-hour context and requires a fresh
        # completed 15-minute candle with directional EMA alignment. No change to
        # the strategy's ten technical votes or the journal/management timeframe.
        setup,_=market_bars(kind,symbol,exchange,interval)
        sr=features(setup).iloc[-1]; side=1 if s['direction']=='LONG' else -1
        setup_age=(pd.Timestamp.now(tz='UTC')-setup.datetime.iloc[-1]).total_seconds()
        gates={'Early entry: fresh 15min trend aligned':bool(900<=setup_age<=1980 and side*(sr.ema20-sr.ema50)>0),
               'Early entry: completed candle trigger':bool(s['technical_checks'].get('Strategy trigger') and s['technical_checks'].get('Directional candle'))}
        s['votes'].update(gates)
        s['failed'].extend(k for k,v in gates.items() if not v)
        if not all(gates.values()):s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
        warnings.append(f'Early entry: completed {analysis_interval} trigger, 15min trend and 1h context; position review remains 15min')
    if kind=='stock':
        from datetime import datetime,time as dt_time
        from zoneinfo import ZoneInfo
        now=datetime.now(ZoneInfo('Asia/Kolkata'))
        if now.weekday()>=5 or not dt_time(9,30)<=now.time()<=dt_time(15,15):
            s['votes']['Research session open']=False;s['failed'].append('Research session open');s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
    if kind not in ('crypto','stock'):
        s['votes']['Executable quote source']=False;s['failed'].append('Executable quote source');s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
    if sent is None: warnings.append('Asset-specific news unavailable; technical setup only, not fully validated')
    if kind=='stock' and fund is None: warnings.append('Indian equity fundamentals unavailable; technical setup only')
    snapshot=None
    if kind in ('crypto','stock'):
        try:
            snapshot=quote(kind,symbol,exchange); bid=snapshot['bid']; ask=snapshot['ask']; mid=(bid+ask)/2
            qok=bool(0<bid<=ask and 0<=time.time()-snapshot['timestamp']<=90 and (kind=='crypto' or ((ask-bid)/mid<=.0015 and abs(mid-float(d.close.iloc[-1]))<=.75*s['atr'])))
        except (HTTPException,KeyError,ValueError,TypeError,IndexError,ZeroDivisionError):qok=False
        quote_check='Fresh valid executable quote' if kind=='crypto' else 'Fresh narrow-spread quote near entry'
        s['votes'][quote_check]=qok
        if not qok:
            s['failed'].append(quote_check); s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None); warnings.append('Quote unavailable or invalid; stock spread/deviation safeguards also apply')
        s['score']=s.get('technical_score',sum(s['votes'].values()))
    if s['direction']!='WAIT' and snapshot:
        from scanner import extra_gates
        if kind=='crypto':
            entry_plan(s,snapshot,p.get('tick'),float(d.close.iloc[-1]))
            if not include_context:
                # Warm optional candles during the baseline scan; never wait on them.
                optional_frames(symbol,exchange,market_bars,('5min','1min','4h','1day','1h','15min'))
                if symbol!='BTCUSD':optional_frames('BTCUSD',exchange,market_bars,('15min',))
        extra_gates(s,snapshot,kind)
        if s.get('cost_warning'):warnings.append(s['cost_warning'])
        if s.get('funding_note'):warnings.append(s['funding_note'])
    s.setdefault('hard_checks',{}).update({k:v for k,v in s['votes'].items() if k not in s.get('technical_checks',{}) and k not in s.get('advisory_checks',{})})
    if kind=='crypto' and s['direction']!='WAIT' and include_context:
        frames=optional_frames(symbol,exchange,market_bars,('5min','15min','1min','4h','1day','1h'))
        btc_frames=optional_frames('BTCUSD',exchange,market_bars,('15min',)) if symbol!='BTCUSD' else frames
        d5=d if analysis_interval=='5min' else frames.get('5min')
        d15=d if analysis_interval=='15min' else setup if setup is not None else frames.get('15min')
        try:
            s['research']=intelligence.assess(s,d5,d15,d15 if symbol=='BTCUSD' else btc_frames.get('15min'))
        except Exception:
            s['research']={'category':'HIGH RISK WATCHLIST','volatility':'Unknown','warnings':['Additional research unavailable; review manually']} 
        if s.get('entry') and s.get('stop'):
            radius=.5*abs(s['entry']-s['stop']);s['research'].update(entry_zone_low=s['entry']-radius,entry_zone_high=s['entry']+radius,valid_until=time.time()+300)
        warnings.extend(s['research']['warnings'])
        intelligence.gate(s)
        if s['direction']!='WAIT' and snapshot and time.time()-snapshot['timestamp']>15:
            try:
                snapshot=quote(kind,symbol,exchange)
                bid,ask,stamp=map(float,(snapshot['bid'],snapshot['ask'],snapshot['timestamp']))
                if not 0<bid<=ask or not 0<=time.time()-stamp<=15 :raise ValueError('Invalid quote')
                from scanner import extra_gates
                entry_plan(s,snapshot,p.get('tick'),float(d.close.iloc[-1]))
                extra_gates(s,snapshot,kind)
            except Exception:
                s['failed'].append('Fresh quote unavailable after entry checks');s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)
            else:
                try:
                    refreshed=intelligence.assess(s,d5,d15,d15 if symbol=='BTCUSD' else btc_frames.get('15min'))
                    s['research'].update(refreshed);intelligence.gate(s)
                except Exception:pass
        if s['direction']!='WAIT':
            try:
                rows=journal.list_rows();warnings.extend(intelligence.capital_context(rows)['warnings'])
                if intelligence.cooldown(rows,symbol,kind,exchange):
                    warning='Same-token loss in last 60 minutes — cooldown advised; review before entry'
                    warnings.append(warning);s['research']['warnings'].append(warning)
                    s['research']['recommendation']='Not recommended for immediate entry — recent loss'
            except Exception:warnings.append('Optional account risk context unavailable')
    if kind=='crypto' and s['direction']!='WAIT' and include_context:
        try:
            enrich(s,d5,d15,hi,snapshot,frames,symbol)
        except Exception:
            s.setdefault('research',{}).setdefault('warnings',[]).append('Optional extended analysis unavailable')
        r=s.setdefault('research',{}); r.setdefault('model_version','short_duration_v2');r['analysis_delay_seconds']=round(max(0,time.time()-(d.datetime.iloc[-1].timestamp()+seconds)),1);r['quote_age_seconds']=round(max(0,time.time()-s.get('entry_quote_at',time.time())),1); radius=.5*abs(s['entry']-s['stop']); r.update(entry_zone_low=s['entry']-radius,entry_zone_high=s['entry']+radius,valid_until=time.time()+300)
        if r['quote_age_seconds']>15:r.setdefault('warnings',[]).append('Quote aged during analysis — revalidate before entry')
        if r['quote_age_seconds']>15 or s.get('entry_moved') or s.get('entry_spread_pct',0)>.15 or any(not v for v in s.get('advisory_checks',{}).values()):
            r.update(category='PREPARE ENTRY',recommendation='Not recommended for immediate entry — qualified for review')
        try:
            entry_quality.assess(s,d,analysis_interval,{**frames, '15min' if interval=='5min' else '1h':hi})
        except Exception:
            r.update(category='PREPARE ENTRY',recommendation='Wait — entry assessment unavailable',readiness_reasons=['Entry assessment unavailable'])
        warnings.extend(w for w in r.get('warnings',[]) if w not in warnings)
    trade_id=None
    if record:
        journal.advance(kind,symbol,exchange,interval,d,seconds)
        if kind=='crypto' and s['direction']!='WAIT':
            scanner.attach_probability(s,kind,interval)
            if scanner.ready(s,kind):trade_id=journal.record(kind,symbol,exchange,interval,s,str(d.datetime.iloc[-1]),publication='manual-ready-v2')
            else:scanner.track_paper({'signal':s,'symbol':symbol,'exchange':exchange,'as_of':str(d.datetime.iloc[-1])},kind,interval)
        else:trade_id=journal.record(kind,symbol,exchange,interval,s,str(d.datetime.iloc[-1]))
    return {'symbol':symbol,'exchange':exchange,'currency':meta.get('currency'),'as_of':str(d.datetime.iloc[-1]),'age_seconds':int(age),'entry_interval':analysis_interval,'management_interval':interval,'data_status':'Completed REST candles; not live executable quotes','signal':s,'news':news,'fundamentals':overview,'warnings':warnings,'backtest':simulate(d,hi,seconds,hi_seconds, float(os.getenv('SCAN_ROUND_TRIP_BPS','20')),kind=kind) if record else None,'trade_id':trade_id,'quote':snapshot,'leverage':3 if kind=='crypto' else 1,'candles':[{'time':str(r.datetime),'close':float(r.close)} for r in d.tail(100).itertuples()]}

@app.get('/api/journal')
def history(_=Depends(auth)):
    rows=journal.list_rows(); resolved=[r for r in rows if r['status'] in ('TARGET','STOP')]; return {'trades':rows,'capital':intelligence.capital_context(rows),'summary':{'signals':len(rows),'targets':sum(r['status']=='TARGET' for r in rows),'stops':sum(r['status']=='STOP' for r in rows),'resolved_win_rate_pct':round(100*sum(r['status']=='TARGET' for r in resolved)/len(resolved),2) if resolved else None,'gross_R':round(sum(r['result_R'] for r in resolved),3),'manual_execution_records':sum(r['actual'] is not None for r in rows)}}
@app.post('/api/journal/refresh')
def refresh(_=Depends(auth)):
    errors=[]; keys=journal.pending_groups()
    for k,s,e,i in keys[:20]:
        try:d,_=market_bars(k,s,e,i);journal.advance(k,s,e,i,d,SECONDS[i])
        except Exception:errors.append(f'{s}: data unavailable')
        finally:journal.mark_group_checked((k,s,e,i))
    return {'errors':errors,'remaining_groups':max(0,len(keys)-20)}

class Execution(BaseModel):
    entry:float=Field(gt=0,allow_inf_nan=False)
    exit:float|None=Field(default=None,gt=0,allow_inf_nan=False)
    notes:str=Field(default='',max_length=500)
@app.post('/api/journal/{id}/actual')
def execution(id:str,body:Execution,_=Depends(auth)):
    try:r=journal.actual(id,body.entry,body.exit,body.notes)
    except ValueError as e:raise HTTPException(409,str(e))
    if not r:raise HTTPException(404,'Signal not found')
    return r

class PartialFill(BaseModel):
    price:float=Field(gt=0,allow_inf_nan=False)
    fraction:float=Field(gt=0,le=1,allow_inf_nan=False)
    fill_id:str=Field(min_length=1,max_length=100)
@app.post('/api/journal/{id}/partial')
def partial_fill(id:str,body:PartialFill,_=Depends(auth)):
    try:r=journal.partial(id,body.price,body.fraction,body.fill_id)
    except ValueError as e:raise HTTPException(409,str(e))
    if not r:raise HTTPException(404,'Signal not found')
    return r

_review_lock=__import__('threading').Lock()
@app.post('/api/positions/review')
def positions_review(_=Depends(auth)):
    if not _review_lock.acquire(blocking=False):
        rows=journal.open_rows();return {'positions':[dict(r.get('latest_review') or {'id':r['id'],'symbol':r['symbol'],'action':'UNAVAILABLE','reasons':['Technical review in progress'], 'stop':r['stop'],'target':r['target'],'checked_at':None}) for r in rows[:10]],'remaining':max(0,len(rows)-10),'cached':True,'server_time':time.time()}
    try:return _positions_review()
    finally:_review_lock.release()

def _positions_review():
    from monitor import review
    rows=journal.open_rows()
    results=[]
    for r in rows[:10]:
        k,s,e,i=(r[x] for x in ('kind','symbol','exchange','interval'))
        try:
            if k not in ('crypto','stock'):raise ValueError('No executable quote source for this market')
            q=quote(k,s,e); bid,ask=q['bid'],q['ask']; age=time.time()-q['timestamp']
            if not (0<bid<=ask and 0<=age<=90):raise ValueError('Stale or invalid quote')
            price=bid if r['direction']=='LONG' else ask
            v=review(r,price)
            if v['action']!='EXIT':
                try:
                    d,_=market_bars(k,s,e,i); h,_=market_bars(k,s,e,{'5min':'15min','15min':'1h','1h':'1day','1day':'1day'}[i]); now=pd.Timestamp.now(tz='UTC'); hi={'5min':'15min','15min':'1h','1h':'1day','1day':'1day'}[i]
                    if i=='1day' or not SECONDS[i]<=(now-d.datetime.iloc[-1]).total_seconds()<=2.2*SECONDS[i] or not SECONDS[hi]<=(now-h.datetime.iloc[-1]).total_seconds()<=2.2*SECONDS[hi]:raise ValueError('Stale or non-independent trend data')
                    # Discretionary reviews need a full new candle opened after actual entry.
                    # Hard stop/target checks above remain immediate.
                    entered=pd.Timestamp(r['actual']['confirmed_at'],unit='s',tz='UTC')
                    if d.datetime.iloc[-1] < entered:
                        v.update(action='WAIT',reasons=['Waiting for first full post-entry completed candle; original stop and target remain active'])
                    else:
                        _,sent,_,_,_=context(s[:-3]+'/USD' if k=='crypto' and s.endswith('USD') else s,k,e)
                        price,stamp=fresh_exit(r);q={'timestamp':stamp}
                        v=review(r,price,strict_indicators(d),strict_indicators(h),sent)
                except Exception:pass # preserve explicit UNAVAILABLE result
            v['quote_age_seconds']=round(time.time()-q['timestamp'],1);v['quote_at']=q['timestamp']
            if v['quote_age_seconds']>90:v.update(action='UNAVAILABLE',reasons=['Quote expired during review; check exchange'],price=None,unrealized_R=None)
        except Exception:
            v={'action':'UNAVAILABLE','reasons':['Fresh executable-side quote unavailable; check broker directly'],'price':None,'unrealized_R':None,'stop':r['stop'],'target':r['target']}
        v['checked_at']=time.time();v['id']=r['id'];v['symbol']=s
        if journal.store_review(r['id'],r['actual'],v):
            results.append(v)
            if v['action']=='PARTIAL EXIT':
                import alerts
                alerts.notify('partial-review:'+r['id']+':'+str(r['actual']['confirmed_at']),f"Market Terminal | PARTIAL EXIT review: {s}\nReview closing {v['suggested_exit_fraction']*100:.0f}% of original position.\n"+'; '.join(v['reasons'])+'\nNo order placed.')
            if v['action']=='EXIT':
                import alerts
                alerts.notify('exit:'+r['id']+':'+str(r['actual']['confirmed_at']),f"Market Terminal | EXIT review: {s}\n"+'; '.join(v['reasons'])+'\nCheck broker immediately; no order placed.')
    return {'positions':results,'remaining':max(0,len(rows)-10),'server_time':time.time()}

@app.post('/api/scan')
def start_scan(kind:str=Query('crypto',pattern='^(crypto|stock|both)$'),interval:str=Query('15min',pattern='^(5min|15min|1h)$'),_=Depends(auth)):
    from scanner import start
    return start(kind,interval,evaluate)
@app.get('/api/scan')
def scan_status(_=Depends(auth)):
    from scanner import status
    return status()

# Single-process scheduler. Runs only while the hosting process is alive.
import threading, scanner, alerts
_scheduler_stop=threading.Event()
_scheduler_state={'last_cycle':None,'last_error':None}
def scheduler_loop():
    next_scan=0; next_review=0; next_refresh=0; next_watch=0; last_full=None
    while not _scheduler_stop.wait(2):
        now=time.monotonic()
        try:
            if now>=next_review:
                next_review=now+60
                pass # separate review worker
            if now>=next_refresh:
                next_refresh=now+300
                pass # separate journal worker
            state=scanner.status(); batch=state.get('started')
            if state.get('state')=='done' and batch!=last_full:
                last_full=batch; next_scan=max(next_scan,now+20); next_watch=now
            if now>=next_scan and not scanner.busy():
                next_scan=now+120
                kind=os.getenv('AUTO_SCAN_MARKET','crypto'); interval=os.getenv('AUTO_SCAN_INTERVAL','15min')
                if kind not in ('crypto','stock','both') or interval not in ('5min','15min','1h'):raise ValueError('Invalid scheduler settings')
                scanner.start(kind,interval,evaluate);_scheduler_state.update(last_cycle=time.time(),last_error=None)
            elif now<next_scan and now>=next_watch and not scanner.busy():
                next_watch=now+15
                scanner.start_watch(os.getenv('AUTO_SCAN_MARKET','crypto'),os.getenv('AUTO_SCAN_INTERVAL','15min'),evaluate)
        except Exception as e:_scheduler_state['last_error']='Scheduler: '+type(e).__name__
@app.on_event('startup')
def launch_scheduler():
    if os.getenv('AUTO_SCAN_ENABLED','false').lower()=='true':
        _scheduler_stop.clear();threading.Thread(target=scheduler_loop,daemon=True).start()
    _scheduler_stop.clear()
    threading.Thread(target=periodic,args=(positions_review,30,'review_error'),daemon=True).start()
    threading.Thread(target=periodic,args=(refresh,300,'refresh_error'),daemon=True).start()
    threading.Thread(target=periodic,args=(barrier_review,5,'quote_error'),daemon=True).start()
    if os.getenv('AUTO_SCAN_ENABLED','false').lower()=='true':threading.Thread(target=periodic,args=(scanner.level_poll,10,'level_watch_error'),daemon=True).start()
@app.on_event('shutdown')
def stop_scheduler():_scheduler_stop.set()
@app.get('/api/automation')
def automation(_=Depends(auth)):
    return {'enabled':os.getenv('AUTO_SCAN_ENABLED','false').lower()=='true','market':os.getenv('AUTO_SCAN_MARKET','crypto'),'telegram_configured':alerts.configured(),'scan_seconds':120,'watch_seconds':15,'review_seconds':30,**_scheduler_state}
@app.post('/api/telegram/test')
def test_telegram(_=Depends(auth)):
    return {'sent':alerts.send('Market Terminal V6: Telegram connection test. No trade signal.')}

@app.get('/api/positions/{trade_id}/chart')
def position_chart(trade_id:str,interval:str=Query('5min',pattern='^(5min|15min|1h)$'),_=Depends(auth)):
    r=journal.get_row(trade_id)
    if not r or not r.get('actual') or r['actual'].get('exit') is not None:
        raise HTTPException(404,'Confirmed open position not found')
    k,s,e=(r[x] for x in ('kind','symbol','exchange'))
    if k not in ('crypto','stock'):raise HTTPException(422,'Chart supports Delta and Indian equities only')
    d,meta=market_bars(k,s,e,interval)
    candles=[]
    for b in d.tail(120).itertuples():
        vals=[float(getattr(b,x)) for x in ('open','high','low','close')]
        if all(math.isfinite(x) and x>0 for x in vals):
            candles.append(dict(time=int(b.datetime.timestamp()),open=vals[0],high=vals[1],low=vals[2],close=vals[3]))
    if not candles:raise HTTPException(502,'No valid chart candles')
    price=None; quote_at=None
    try:
        price,quote_at=fresh_exit(r)
    except Exception:pass
    entry=float(r['actual']['entry']);side=1 if r['direction']=='LONG' else -1
    return dict(id=r['id'],symbol=s,exchange=e,direction=r['direction'],currency=meta.get('currency'),interval=interval,candles=candles,entry=entry,stop=r['stop'],target=r['target'],confirmed_at=r['actual'].get('confirmed_at'),price=price,quote_at=quote_at,price_return_pct=100*side*(price-entry)/entry if price is not None else None,remaining_fraction=max(0,1-sum(f['fraction'] for f in r['actual'].get('partials',[]))),candle_end=candles[-1]['time']+SECONDS[interval],server_time=time.time())


def periodic(fn,interval,key):
    while not _scheduler_stop.is_set():
        try:fn();_scheduler_state[key]=None
        except Exception as e:_scheduler_state[key]=type(e).__name__
        if _scheduler_stop.wait(interval):break

def open_row(id):
    r=journal.get_row(id)
    if not r or not r.get('actual') or r['actual'].get('exit') is not None:raise HTTPException(404,'Open journal position not found')
    return r

def fresh_exit(r):
    try:
        q=quote(r['kind'],r['symbol'],r['exchange']);bid,ask,stamp=map(float,(q['bid'],q['ask'],q['timestamp']))
        if not all(map(math.isfinite,(bid,ask,stamp))) or not 0<bid<=ask or not 0<=time.time()-stamp<=15:raise ValueError()
        price=bid if r['direction']=='LONG' else ask
        return price,stamp
    except Exception:raise HTTPException(503,'Fresh exit-side quote unavailable; check exchange')

# Advisory only: track observed favourable movement using fresh executable-side quotes.
# In-memory peaks reset on process restart; no changes to the strategy or protective levels.
_peak_lock=threading.Lock()
_peaks={}
def position_advice(r,price,stamp):
    a=r['actual']; side=1 if r['direction']=='LONG' else -1
    entry=float(a['entry']); risk=side*(entry-r['stop']); reward=side*(r['target']-entry)
    if risk<=0 or reward<=0:return {'warning':None}
    move=side*(price-entry); key=(r['id'],a['confirmed_at'])
    with _peak_lock:
        old=_peaks.get(key,(0.0,0.0)); stored=float((r.get('mfe') or {}).get('peak_move',0.0))
        peak=max(old[0],stored,move);_peaks[key]=(peak,max(old[1],stamp))
    try:journal.update_excursion(r['id'],move)   # persisted; never lets storage errors break advice
    except Exception:pass
    progress=move/reward; peak_progress=peak/reward
    retrace=(peak-move)/peak if peak>0 else 0
    booked=sum(f['fraction'] for f in a.get('partials',[]))
    fraction=max(0,min(.5-booked,1-booked))
    warning=None;reason=None
    if side*(price-r['stop'])<=0 or side*(price-r['target'])>=0:pass
    elif fraction>0 and move>0 and progress>=.8:
        warning='NEAR TARGET';reason='At least 80% of target movement achieved; review partial profit booking.'
    elif fraction>0 and peak_progress>=.35 and retrace>=.30:
        warning='PROFIT REVERSAL WARNING';reason='At least 30% of observed favourable movement has been given back; review reducing exposure.'
    elif fraction>0 and move/risk<=-.7:
        warning='LOSS REDUCTION WARNING';reason='At least 70% of planned stop distance consumed; review reducing exposure. Stop hit is not certain.'
    cost_R=r.get('estimated_round_trip_cost_R'); estimated_cost=float(cost_R)*abs(r['entry']-r['stop']) if cost_R is not None else None
    if warning and estimated_cost is not None and move<=estimated_cost and move>0:reason+=' Gross gain may not cover estimated round-trip costs.'
    elapsed=max(0,time.time()-a['confirmed_at'])
    if warning is None and side*(price-r['stop'])>0 and side*(price-r['target'])<0 and elapsed>=1800 and progress<.35:
        warning='MOMENTUM REVIEW';reason='Trade open over 30 minutes with limited target progress; review momentum. No forced exit.'
    return {'elapsed_minutes':round(elapsed/60,1),'warning':warning,'reason':reason,'suggested_exit_fraction':fraction if warning and warning!='MOMENTUM REVIEW' else None,'target_progress':progress,'peak_target_progress':peak_progress,'profit_retracement':retrace,'remaining_fraction':max(0,1-booked)}

@app.get('/api/positions/{id}/quote')
def position_quote(id:str,_=Depends(auth)):
    r=open_row(id);price,stamp=fresh_exit(r);side=1 if r['direction']=='LONG' else -1
    return {'id':id,'price':price,'quote_at':stamp,'return_pct':100*side*(price-r['actual']['entry'])/r['actual']['entry'],'stop_breached':side*(price-r['stop'])<=0,'target_reached':side*(price-r['target'])>=0,'server_time':time.time(),'advice':position_advice(r,price,stamp)}

@app.post('/api/positions/{id}/close')
def position_close(id:str,_=Depends(auth)):
    # Idempotent full journal closure; never sends an exchange order.
    try:
        r=journal.get_row(id)
        if not r or not r.get('actual'):raise HTTPException(404,'Open journal position not found')
        if r['actual'].get('exit') is not None:return r
        price,stamp=fresh_exit(r)
        result=journal.close_at_quote(id,r['actual'],price,stamp)
        if not result:raise HTTPException(404,'Journal position not found')
        return result
    except HTTPException:raise
    except ValueError as e:raise HTTPException(409,str(e))
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Journal close failed for %s',id)
        raise HTTPException(503,'Unable to save closure. Refresh history before retrying; check Render logs if repeated.')


def barrier_review():
    rows=journal.open_rows()
    keys={(r['id'],r['actual']['confirmed_at']) for r in rows if r.get('actual') and r['actual'].get('exit') is None}
    with _peak_lock:
        for key in list(_peaks):
            if key not in keys:_peaks.pop(key,None)
    for r in rows:
        a=r.get('actual')
        if not a or a.get('exit') is not None:continue
        try:price,stamp=fresh_exit(r)
        except HTTPException:continue
        side=1 if r['direction']=='LONG' else -1
        if side*(price-r['stop'])<=0 or side*(price-r['target'])>=0:
            reason='Stop breached' if side*(price-r['stop'])<=0 else 'Target reached'
            alerts.notify('barrier:'+reason+':'+r['id']+':'+str(a['confirmed_at']),f"Market Terminal | {reason}: {r['symbol']}\nFresh exit-side quote: {price:.10g}\nCheck actual exchange order immediately. No order placed.")
        else:
            advice=position_advice(r,price,stamp)
            if advice.get('warning'):
                alerts.notify('advice:'+advice['warning']+':'+r['id']+':'+str(a['confirmed_at']),f"Market Terminal | {advice['warning']}: {r['symbol']}\n{advice['reason']}\n"+(f"Review reducing {advice['suggested_exit_fraction']*100:.0f}% of original position. " if advice.get('suggested_exit_fraction') is not None else '')+'No order placed.')


class ExitCorrection(BaseModel):
    price:float=Field(gt=0,allow_inf_nan=False)
@app.post('/api/journal/{id}/reconcile-exit')
def reconcile_exit(id:str,body:ExitCorrection,_=Depends(auth)):
    try:return journal.reconcile_exit(id,body.price)
    except ValueError as e:raise HTTPException(409,str(e))
