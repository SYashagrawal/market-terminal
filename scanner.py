"""Bounded, read-only scanner. Scores are heuristic, not probabilities."""
import math,time,threading,copy,os
from providers import catalog,get,DELTA,KITE,kite_headers
import journal
from collections import Counter
import alerts
import upstox_data as up
from fastapi import HTTPException
from research_plus import cached_micro,ingest_tickers

def num(x):
    try:
        n=float(x); return n if math.isfinite(n) else 0
    except (TypeError,ValueError):return 0

def extra_gates(s,q,kind):
    if s['direction']=='WAIT':return
    side=1 if s['direction']=='LONG' else -1
    bid,ask=num(q.get('bid')),num(q.get('ask')); risk=abs(s['entry']-s['stop']); entry=s['entry']
    # Conservative configurable cost assumptions, not exchange fee quotations.
    cost_bps=num(os.getenv('SCAN_ROUND_TRIP_BPS','20'))
    cost=entry*max(0,cost_bps)/10000+(ask-bid)
    gates={'Trading friction within risk limit':0<=cost<= (.60 if kind=='crypto' else .30)*risk,
           'Executable entry within 0.5R':abs((ask if side==1 else bid)-s.get('entry_reference',entry))<=.5*risk}
    if kind=='crypto':
        raw=q.get('funding_rate')
        try: funding=float(raw)
        except (TypeError,ValueError): funding=float('nan')
        # Delta funding field is percentage points; flag expensive crowded side.
        # Missing funding is optional data (brief §24): note it, do not fail. Known extreme adverse funding still fails.
        gates['Funding not excessively adverse']=(not math.isfinite(funding)) or funding*side<=.05
        if not math.isfinite(funding):s['funding_note']='Funding rate unavailable; funding cost not assessed'
    s['votes'].update(gates);s['failed']=[k for k,v in s['votes'].items() if not v];s['score']=s.get('technical_score',sum(s['votes'].values()));s.setdefault('advisory_checks' if kind=='crypto' else 'hard_checks',{}).update(gates)
    s['estimated_round_trip_cost_R']=cost/risk
    s['net_reward_risk']=(3-cost/risk)/(1+cost/risk)
    if kind=='crypto' and cost/risk>.30:s['cost_warning']='Estimated costs exceed 30% of stop risk; review net reward/risk before entry.'
    if kind!='crypto' and not all(gates.values()):s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)

def prefilter(kind):
    rows=catalog(kind,int(time.time()/3600)); eligible=[]; missing=0
    if kind=='crypto':
        data=get(DELTA+'/tickers',{'contract_types':'perpetual_futures'})['result']; quotes={r['symbol']:r for r in data}
        try:ingest_tickers(quotes,[r['symbol'] for r in rows])
        except Exception:pass
    elif up.enabled():
        quotes=up.quotes(rows)
    else:
        quotes={}; keys=[r['exchange']+':'+r['symbol'] for r in rows]
        for i in range(0,len(keys),500):
            quotes.update(get(KITE+'/quote',[('i',k) for k in keys[i:i+500]],kite_headers())['data'])
    for p in rows:
        q=quotes.get(p['symbol'] if kind=='crypto' else p['token'] if up.enabled() else p['exchange']+':'+p['symbol'])
        if not q:missing+=1;continue
        try:
            if kind=='crypto':
                bid=num(q['quotes']['best_bid']);ask=num(q['quotes']['best_ask']); turnover=num(q.get('turnover_usd')); stamp=num(q.get('timestamp'));stamp=stamp/1e6 if stamp>1e14 else stamp/1000 if stamp>1e11 else stamp
            elif up.enabled():
                q=up.normalize(q);bid=q['bid'];ask=q['ask'];turnover=q['volume']*q['last_price'];stamp=q['timestamp']
            else:
                import pandas as pd
                bid=num(q['depth']['buy'][0]['price']);ask=num(q['depth']['sell'][0]['price']);turnover=num(q.get('volume'))*num(q.get('last_price'));t=pd.Timestamp(q['timestamp']);stamp=(t.tz_localize('Asia/Kolkata') if t.tzinfo is None else t).timestamp()
            if not (0<bid<=ask and 0<=time.time()-stamp<=90 and (ask-bid)/((ask+bid)/2)<=(float(os.getenv('MAX_CRYPTO_SPREAD_PCT','1'))/100 if kind=='crypto' else .0015) and turnover>=(100000 if kind=='crypto' else 10000000)):continue
            eligible.append((turnover,p))
        except (KeyError,TypeError,ValueError,IndexError):missing+=1
    eligible.sort(key=lambda x:-x[0]);return rows,eligible,missing

_lock=threading.Lock();_state={'state':'idle'};_level_lock=threading.Lock();_level_watch={}
def status():
    with _lock:return copy.deepcopy(_state)
def update(**kwargs):
    with _lock:_state.update(kwargs)
def busy():
    with _lock:return _state.get('state')=='running' or bool(_state.get('fast_running'))

def start(kind,interval,evaluate):
    with _lock:
        if _state.get('state')=='running' or _state.get('fast_running'):return copy.deepcopy(_state)
        _state.clear();_state.update(state='running',market=kind,interval=interval,progress={},errors=[],results=[],rejections={},watchlist=[],pending_entries=[],started=time.time())
    threading.Thread(target=run,args=(kind,interval,evaluate),daemon=True).start();return status()

def timing_gate(s,kind):
    """Retain the original extension vote; no additional rejection."""
    return

def attach_probability(s,kind,interval,entry_interval=None):
    """Broader historical fallback; never invent probabilities or gate signals."""
    r=s.setdefault('research',{});r['probability_entry_interval']=entry_interval or interval
    result={'pct':None,'sample':0,'method':'No sufficient comparable 30-minute outcomes; not a calibrated forecast'}
    try:
        rows=journal.list_rows(); pool={}
        for h in rows:
            hr=h.get('research') or {}
            if h.get('kind')!=kind or h.get('direction')!=s.get('direction') or h.get('status') not in ('TARGET','STOP','TIMEOUT') or hr.get('model_version')!='short_duration_v2':continue
            if (h.get('technical_score') or 0)<7:continue
            if hr.get('readiness_model') in ('quality_v1','quality_v2') and not (hr.get('category')=='ENTRY READY' or hr.get('setup_ready') is True):continue
            key=(h['symbol'],h['exchange'],h['as_of'],h['direction'])
            if key not in pool or h['created']<pool[key]['created']:pool[key]=h
        base=list(pool.values())
        def same_vol(h):return (h.get('research') or {}).get('volatility')==r.get('volatility')
        def same_score(h):return abs((h.get('technical_score') or 0)-s.get('technical_score',0))<=1
        def same_model(h):return (h.get('research') or {}).get('readiness_model')=='quality_v2'
        tiers=[('Current readiness model, matching timeframe, score and volatility',[h for h in base if same_model(h) and h.get('interval')==interval and same_score(h) and same_vol(h)]),('Current readiness model, same direction',[h for h in base if same_model(h)]),('Earlier/current 30-minute model, matching timeframe and score',[h for h in base if h.get('interval')==interval and same_score(h)]),('Earlier/current 30-minute model, same direction',base)]
        method,matched=next(((label,rr) for label,rr in tiers if len(rr)>=20),tiers[-1]);n=len(matched);wins=sum(h['status']=='TARGET' for h in matched)
        result.update(sample=n,wins=wins,method=method+'; descriptive target-before-stop frequency including timeouts; not calibrated',reliability='Limited / baseline transfer' if not method.startswith('Current readiness') else 'Preliminary historical estimate')
        if n>=20:
            f=wins/n;z=1.96;den=1+z*z/n;center=(f+z*z/(2*n))/den;half=z*math.sqrt(f*(1-f)/n+z*z/(4*n*n))/den
            result.update(pct=round(100*f,2),raw_pct=100*f,low=round(100*max(0,center-half),1),high=round(100*min(1,center+half),1))
    except Exception:pass
    r['win_probability']=result


def ready(s,kind):
    """Recommendation gate, not discovery. Unknown probability is not a pass."""
    if kind!='crypto':return True
    r=s.setdefault('research',{}); wp=r.get('win_probability') or {}; reasons=list(r.get('readiness_reasons') or [])
    setup_ready=r.get('setup_ready',r.get('category')=='ENTRY READY');r['setup_ready']=setup_ready
    if s.get('technical_score',0)<7:reasons.append('At least 7/10 technical factors required')
    pct=wp.get('raw_pct',wp.get('pct'))
    if pct is None or wp.get('sample',0)<20:reasons.append('Win estimate unavailable — collecting paper outcomes (20 minimum)')
    elif not math.isfinite(float(pct)) or float(pct)<=60:reasons.append('Historical win estimate must be strictly above 60%')
    if not setup_ready and not reasons:reasons.append('Entry confirmation pending')
    r['readiness_reasons']=list(dict.fromkeys(reasons))
    if reasons:
        r['category']='PREPARE ENTRY';r['recommendation']='Watch only — '+reasons[0];return False
    r['category']='ENTRY READY';r['recommendation']='Entry criteria passed — historical estimate is not a guarantee';return True

def track_paper(d,k,iv):
    """Collect eligible setup outcomes even when no probability exists. Never an entry alert."""
    s=d['signal'];r=s.get('research',{})
    if k!='crypto' or not r.get('setup_ready') or s.get('technical_score',0)<7:return
    paper=copy.deepcopy(s);paper['research']['paper_only']=True
    journal.record(k,d['symbol'],d['exchange'],iv,paper,d['as_of'],publication='probability-training-v2')


def pending_item(d,k,iv):
    s=d['signal'];return {'kind':k,'symbol':d['symbol'],'exchange':d['exchange'],'signal':s,'as_of':d['as_of'],'entry_interval':iv,'management_interval':d.get('management_interval',iv),'warnings':d.get('warnings',[])}

def store_pending(t):
    if t['kind']=='crypto':
        s=t['signal'];r=s.get('research',{});key=(t['symbol'],t['exchange']);now=time.time()
        with _level_lock:
            prior=_level_watch.get(key,{})
            _level_watch[key]={'first_seen':prior.get('first_seen',now),'updated':now,'zones':r.get('support_resistance',[]),'hit_at':prior.get('hit_at'),'price':prior.get('price')}
            r['setup_first_seen']=_level_watch[key]['first_seen'];r['level_reached_at']=_level_watch[key]['hit_at']
    with _lock:
        arr=[p for p in _state.get('pending_entries',[]) if (p['kind'],p['symbol'],p['exchange'])!=(t['kind'],t['symbol'],t['exchange'])];arr.append(copy.deepcopy(t));_state['pending_entries']=arr

def clear_pending(t):
    with _level_lock:_level_watch.pop((t['symbol'],t['exchange']),None)
    with _lock:_state['pending_entries']=[p for p in _state.get('pending_entries',[]) if (p['kind'],p['symbol'],p['exchange'])!=(t['kind'],t['symbol'],t['exchange'])]


def level_poll():
    """Independent lightweight REST quote watcher. Never publishes or runs deep scans."""
    now=time.time()
    with _level_lock:
        for key in list(_level_watch):
            if now-_level_watch[key]['updated']>900:_level_watch.pop(key,None)
        pool=copy.deepcopy(_level_watch)
    if not pool:return
    quotes={r['symbol']:r for r in get(DELTA+'/tickers',{'contract_types':'perpetual_futures'})['result']}
    hits=0
    for key,item in pool.items():
        q=quotes.get(key[0],{}); bid=num(q.get('quotes',{}).get('best_bid'));ask=num(q.get('quotes',{}).get('best_ask'));stamp=num(q.get('timestamp'));stamp=stamp/1e6 if stamp>1e14 else stamp/1000 if stamp>1e11 else stamp
        if not 0<bid<=ask or not 0<=now-stamp<=90:continue
        price=(bid+ask)/2;prev=item.get('price'); hit=any(z['low']<=price<=z['high'] or (prev is not None and min(prev,price)<=z['high'] and max(prev,price)>=z['low']) for z in item['zones'])
        with _level_lock:
            current=_level_watch.get(key)
            if current is None:continue
            current['price']=price
            if hit and (not current.get('hit_at') or now-current['hit_at']>60):current['hit_at']=now;hits+=1
    update(level_watch_count=len(pool),level_watch_hits=hits,level_watch_at=now)

def priority_keys():
    with _level_lock:return {key for key,item in _level_watch.items() if item.get('hit_at') and time.time()-item['hit_at']<120}

def occupied_keys():
    return {(r['kind'],r['symbol'],r['exchange']) for r in journal.list_rows() if r.get('actual') and r['actual'].get('exit') is None}

def primary_candidate(evaluate,symbol,exchange,kind,interval,include_context=False):
    """5-minute primary, 15-minute fallback; optional failure cannot erase baseline."""
    choices=('5min','15min') if kind=='crypto' and interval in ('5min','15min') else (interval,)
    last=None; error=None
    for iv in choices:
        try:
            d=evaluate(symbol,exchange,kind,iv,record=False,include_context=include_context)
            if d['signal']['direction']!='WAIT' and (kind!='crypto' or d['signal'].get('technical_score',0)>=7):return d
            if last is None or (d['signal']['direction']!='WAIT',d['signal'].get('technical_score',0))>(last['signal']['direction']!='WAIT',last['signal'].get('technical_score',0)):last=d
        except Exception as exc:error=exc
    if last is not None:return last
    raise error

def run(kind,interval,evaluate):
    update(state='running',results=[],errors=[],rejections={},watchlist=[],pending_entries=[],started=time.time(),market=kind,interval=interval,progress={})
    try:
        candidates=[]; published=[]; progress={};errors=[]; rejects=Counter(); near=[]; early_pool=[]; occupied=occupied_keys()
        for k in (['crypto','stock'] if kind=='both' else [kind]):
            if k=='stock':
                from datetime import datetime,time as dt_time
                from zoneinfo import ZoneInfo
                now=datetime.now(ZoneInfo('Asia/Kolkata'))
                if now.weekday()>=5 or not dt_time(9,30)<=now.time()<=dt_time(15,15):
                    errors.append('stock: outside weekday research session (holidays not checked)');continue
            try:rows,eligible,missing=prefilter(k)
            except Exception as e:errors.append(k+': '+str(getattr(e,'detail','market data unavailable')));continue
            cap=max(0,int(os.getenv('SCAN_MAX_PER_MARKET','0'))); chosen=[p for _,p in eligible if (k,p['symbol'],p['exchange']) not in occupied]; available=len(chosen); priority=priority_keys(); chosen.sort(key=lambda p:(p['symbol'],p['exchange']) not in priority); chosen=chosen[:cap] if cap else chosen
            progress[k]={'catalog':len(rows),'missing_quotes':missing,'liquid':len(eligible),'deep_scan_planned':len(chosen),'checked':0,'failed':0,'eligible_unoccupied':available};update(progress=copy.deepcopy(progress),errors=errors[:])
            for p in chosen:
                try:
                    d=primary_candidate(evaluate,p['symbol'],p['exchange'],k,interval)
                    sig=d['signal']; timing_gate(sig,k)
                    if k=='crypto' and interval in ('5min','15min') and sig.get('technical_score',0)>=5:
                        early_pool.append({'symbol':p['symbol'],'exchange':p['exchange'],'technical_score':sig['technical_score']})
                    if sig['direction']!='WAIT':candidates.append((k,d))
                    else:
                        reasons=d['signal'].get('failed') or ['Other qualification gate']; rejects.update(reasons); near.append({'symbol':p['symbol'],'exchange':p['exchange'],'failed':reasons,'technical_score':d['signal'].get('technical_score',0),'research':sig.get('research',{})}); near.sort(key=lambda x:(-x['technical_score'],len(x['failed']))); near=near[:10]
                except Exception as e:progress[k]['failed']+=1; rejects['Data/analysis unavailable: '+str(getattr(e,'detail',type(e).__name__))]+=1
                progress[k]['checked']+=1;update(progress=copy.deepcopy(progress),rejections=dict(rejects),watchlist=near[:])
                time.sleep(.12)
        # Lower estimated friction first; re-fetch quote/context before publication.
        candidates.sort(key=lambda item:(not item[1]['signal'].get('technical_checks',{}).get('Strategy trigger',False),not item[1]['signal'].get('technical_checks',{}).get('Directional candle',False),bool(item[1]['signal'].get('entry_moved',False)),-item[1]['signal'].get('technical_score',0),item[1]['signal'].get('estimated_round_trip_cost_R',1)))
        for k,d in candidates:
            try:
                iv=d.get('management_interval',interval)
                try:
                    fresh=evaluate(d['symbol'],d['exchange'],k,iv,record=False,include_context=True)
                except Exception:
                    if k!='crypto' or iv!='5min':raise
                    iv='15min';fresh=evaluate(d['symbol'],d['exchange'],k,iv,record=False,include_context=True)
                s=fresh['signal']; timing_gate(s,k)
                if k=='crypto' and iv=='5min' and s['direction']=='WAIT':
                    fresh=evaluate(d['symbol'],d['exchange'],k,'15min',record=False,include_context=True);s=fresh['signal'];iv='15min'
                if s['direction']=='WAIT' or s['direction']!=d['signal']['direction']:
                    rejects.update(s.get('failed') or ['Final direction changed or revalidation failed']);continue
                if any(r['kind']==k and r['symbol']==d['symbol'] and r['exchange']==d['exchange'] and r.get('actual') and r['actual'].get('exit') is None for r in journal.list_rows()):continue
                attach_probability(s,k,iv)
                if not ready(s,k):
                    track_paper(fresh,k,iv)
                    store_pending(pending_item(fresh,k,iv));continue
                tid=journal.record(k,d['symbol'],d['exchange'],iv,s,fresh['as_of'],publication=status()['started'])
                if not tid:continue
                clear_pending(pending_item(fresh,k,iv))
                t={'kind':k,'symbol':d['symbol'],'exchange':d['exchange'],'signal':s,'warnings':fresh['warnings'],'as_of':fresh['as_of'],'trade_id':tid,'entry_interval':iv,'management_interval':iv}; published.append(t); update(results=copy.deepcopy(published)); t['notification']=alerts.signal(t); update(results=copy.deepcopy(published),notification=t['notification']);
                if len(published)>=max(1,min(5,int(os.getenv('SCAN_MAX_SIGNALS','3')))):break
            except Exception:errors.append(d['symbol']+': final verification unavailable')
        open_keys=occupied_keys()
        pending_keys={(r['symbol'],r['exchange']) for r in status().get('pending_entries',[])}
        early_pool.sort(key=lambda r:((r['symbol'],r['exchange']) not in pending_keys,-r['technical_score']))
        early_pool=[r for r in early_pool if ('crypto',r['symbol'],r['exchange']) not in open_keys and not any(t['symbol']==r['symbol'] and t['exchange']==r['exchange'] for t in published)][:max(8,min(24,int(os.getenv('EARLY_WATCH_MAX','16'))))]
        update(state='done',errors=errors,finished=time.time(),qualified_before_recheck=len(candidates),rejections=dict(rejects),watchlist=near[:],entry_watch=early_pool,watch_created=time.time(),fast_running=False,fast_status='Watching' if early_pool else 'No early watchlist candidates',fast_checked=0)
    except Exception as e:update(state='error',errors=['Scan interrupted: '+type(e).__name__],finished=time.time())


def start_watch(kind,interval,evaluate):
    """Recheck a bounded watchlist between full scans, never concurrently."""
    if kind not in ('crypto','both') or interval not in ('5min','15min'):return False
    with _lock:
        if (_state.get('state')!='done' or _state.get('fast_running') or
            _state.get('market')!=kind or _state.get('interval')!=interval or
            time.time()-_state.get('watch_created',0)>900 or not _state.get('entry_watch')):return False
        cap=max(1,min(5,int(os.getenv('SCAN_MAX_SIGNALS','3'))))
        if len(_state.get('results',[]))>=cap:return False
        pool=copy.deepcopy(_state['entry_watch']); priority=priority_keys();pool.sort(key=lambda p:(p['symbol'],p['exchange']) not in priority); _state.update(fast_running=True,fast_status='Checking early entries',fast_checked=0)
    try:threading.Thread(target=run_watch,args=(pool,evaluate,cap),daemon=True).start()
    except Exception:update(fast_running=False,fast_status='Early worker could not start');return False
    return True


def run_watch(pool,evaluate,cap):
    checked=0; published=0; failures=0; waiting=0
    try:
        _,eligible,_=prefilter('crypto')
        liquid={(p['symbol'],p['exchange']) for _,p in eligible}
        for p in pool:
            if len(status().get('results',[]))>=cap:break
            sym,ex=p['symbol'],p['exchange']
            if (sym,ex) not in liquid or ('crypto',sym,ex) in occupied_keys():
                clear_pending({'kind':'crypto','symbol':sym,'exchange':ex});continue
            checked+=1
            try:
                entry_iv='5min';d=None
                if cached_micro(sym,ex):
                    try:
                        micro=evaluate(sym,ex,'crypto','15min',record=False,include_context=False,entry_interval='1min')
                        if micro['signal']['direction']!='WAIT':d=micro;entry_iv='1min'
                    except Exception:pass
                if d is None:d=evaluate(sym,ex,'crypto','15min',record=False,include_context=False,entry_interval='5min')
                sig=d['signal'];timing_gate(sig,'crypto')
                if sig['direction']=='WAIT':
                    entry_iv='5min';d=primary_candidate(evaluate,sym,ex,'crypto','5min');sig=d['signal']
                    if sig['direction']=='WAIT':
                        clear_pending({'kind':'crypto','symbol':sym,'exchange':ex});waiting+=1;continue
                    manage=d.get('management_interval','5min');entry_iv=d.get('entry_interval',manage);fresh=evaluate(sym,ex,'crypto',manage,record=False,include_context=True)
                else:
                    manage='15min';fresh=evaluate(sym,ex,'crypto',manage,record=False,include_context=True,entry_interval=entry_iv)
                sig2=fresh['signal'];timing_gate(sig2,'crypto')
                if sig2['direction']=='WAIT' or sig2['direction']!=sig['direction']:
                    clear_pending({'kind':'crypto','symbol':sym,'exchange':ex});waiting+=1;continue
                if ('crypto',sym,ex) in occupied_keys():continue
                if any(t['symbol']==sym and t['exchange']==ex for t in status().get('results',[])):continue
                attach_probability(sig2,'crypto',manage,entry_interval=entry_iv)
                if not ready(sig2,'crypto'):
                    track_paper(fresh,'crypto',manage)
                    store_pending(pending_item(fresh,'crypto',entry_iv));waiting+=1;continue
                clear_pending(pending_item(fresh,'crypto',entry_iv))
                tid=journal.record('crypto',sym,ex,manage,sig2,fresh['as_of'],publication=status()['started'])
                if not tid:continue
                t={'kind':'crypto','symbol':sym,'exchange':ex,'signal':sig2,'warnings':fresh['warnings'],'as_of':fresh['as_of'],'trade_id':tid,'entry_interval':entry_iv,'management_interval':manage}
                # Publish immediately rather than waiting for all watchlist instruments.
                with _lock:
                    _state['results'].append(copy.deepcopy(t));_state['finished']=time.time()
                published+=1
                notification=alerts.signal(t)
                with _lock:
                    for item in _state['results']:
                        if item['trade_id']==tid:item['notification']=notification
            except Exception:failures+=1
            finally:update(fast_checked=checked)
            time.sleep(.12)
        update(fast_status=f'Early watch: {checked} checked, {published} new, {waiting} waiting, {failures} unavailable',fast_last=time.time())
    except Exception as e:update(fast_status='Early watch unavailable: '+type(e).__name__,fast_last=time.time())
    finally:update(fast_running=False)
