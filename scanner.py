"""Bounded, read-only scanner. Scores are heuristic, not probabilities."""
import math,time,threading,copy,os
from providers import catalog,get,DELTA,KITE,kite_headers
import journal
from collections import Counter
import alerts
import upstox_data as up
from fastapi import HTTPException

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
           'Executable entry within 0.5R':abs((ask if side==1 else bid)-entry)<=.5*risk}
    if kind=='crypto':
        raw=q.get('funding_rate')
        try: funding=float(raw)
        except (TypeError,ValueError): funding=float('nan')
        # Delta funding field is percentage points; reject expensive crowded side.
        gates['Funding not excessively adverse']=math.isfinite(funding) and funding*side<=.05
    s['votes'].update(gates);s['failed']=[k for k,v in s['votes'].items() if not v];s['score']=s.get('technical_score',sum(s['votes'].values()));s.setdefault('hard_checks',{}).update(gates)
    s['estimated_round_trip_cost_R']=cost/risk
    s['net_reward_risk']=(3-cost/risk)/(1+cost/risk)
    if kind=='crypto' and cost/risk>.30:s['cost_warning']='Estimated costs exceed 30% of stop risk; review net reward/risk before entry.'
    if not all(gates.values()):s.update(direction='WAIT',entry=None,stop=None,target=None,risk_reward=None)

def prefilter(kind):
    rows=catalog(kind,int(time.time()/3600)); eligible=[]; missing=0
    if kind=='crypto':
        data=get(DELTA+'/tickers',{'contract_types':'perpetual_futures'})['result']; quotes={r['symbol']:r for r in data}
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
            if not (0<bid<=ask and 0<=time.time()-stamp<=90 and (ask-bid)/((ask+bid)/2)<=.0015 and turnover>=(100000 if kind=='crypto' else 10000000)):continue
            eligible.append((turnover,p))
        except (KeyError,TypeError,ValueError,IndexError):missing+=1
    eligible.sort(key=lambda x:-x[0]);return rows,eligible,missing

_lock=threading.Lock();_state={'state':'idle'}
def status():
    with _lock:return copy.deepcopy(_state)
def update(**kwargs):
    with _lock:_state.update(kwargs)
def start(kind,interval,evaluate):
    with _lock:
        if _state.get('state')=='running':return copy.deepcopy(_state)
        _state.clear();_state.update(state='running',market=kind,interval=interval,progress={},errors=[],results=[],rejections={},watchlist=[],started=time.time())
    threading.Thread(target=run,args=(kind,interval,evaluate),daemon=True).start();return status()

def run(kind,interval,evaluate):
    update(state='running',results=[],errors=[],rejections={},watchlist=[],started=time.time(),market=kind,interval=interval,progress={})
    try:
        candidates=[]; published=[]; progress={};errors=[]; rejects=Counter(); near=[]; occupied={(r['kind'],r['symbol'],r['exchange']) for r in journal.list_rows() if r['status'] in ('PENDING','OPEN') or (r.get('actual') and r['actual'].get('exit') is None)}
        for k in (['crypto','stock'] if kind=='both' else [kind]):
            if k=='stock':
                from datetime import datetime,time as dt_time
                from zoneinfo import ZoneInfo
                now=datetime.now(ZoneInfo('Asia/Kolkata'))
                if now.weekday()>=5 or not dt_time(9,30)<=now.time()<=dt_time(15,15):
                    errors.append('stock: outside weekday research session (holidays not checked)');continue
            try:rows,eligible,missing=prefilter(k)
            except Exception as e:errors.append(k+': '+str(getattr(e,'detail','market data unavailable')));continue
            cap=max(0,int(os.getenv('SCAN_MAX_PER_MARKET','0'))); chosen=[p for _,p in eligible if (k,p['symbol'],p['exchange']) not in occupied]; available=len(chosen); chosen=chosen[:cap] if cap else chosen
            progress[k]={'catalog':len(rows),'missing_quotes':missing,'liquid':len(eligible),'deep_scan_planned':len(chosen),'checked':0,'failed':0,'eligible_unoccupied':available};update(progress=copy.deepcopy(progress),errors=errors[:])
            for p in chosen:
                try:
                    d=evaluate(p['symbol'],p['exchange'],k,interval,record=False,include_context=False)
                    if d['signal']['direction']!='WAIT':candidates.append((k,d))
                    else:
                        reasons=d['signal'].get('failed') or ['Other qualification gate']; rejects.update(reasons); near.append({'symbol':p['symbol'],'exchange':p['exchange'],'failed':reasons,'technical_score':d['signal'].get('technical_score',0)}); near.sort(key=lambda x:(-x['technical_score'],len(x['failed']))); near=near[:10]
                except Exception as e:progress[k]['failed']+=1; rejects['Data/analysis unavailable: '+str(getattr(e,'detail',type(e).__name__))]+=1
                progress[k]['checked']+=1;update(progress=copy.deepcopy(progress),rejections=dict(rejects),watchlist=near[:])
                time.sleep(.12)
        # Lower estimated friction first; re-fetch quote/context before publication.
        candidates.sort(key=lambda item:(-item[1]['signal'].get('technical_score',0),item[1]['signal'].get('estimated_round_trip_cost_R',1)))
        for k,d in candidates:
            try:
                fresh=evaluate(d['symbol'],d['exchange'],k,interval,record=False,include_context=True);s=fresh['signal']
                if s['direction']=='WAIT':
                    rejects.update(s.get('failed') or ['Final revalidation failed']);continue
                if any(r['kind']==k and r['symbol']==d['symbol'] and r['exchange']==d['exchange'] and (r['status'] in ('PENDING','OPEN') or (r.get('actual') and r['actual'].get('exit') is None)) for r in journal.list_rows()):continue
                tid=journal.record(k,d['symbol'],d['exchange'],interval,s,fresh['as_of']);t={'kind':k,'symbol':d['symbol'],'exchange':d['exchange'],'signal':s,'warnings':fresh['warnings'],'as_of':fresh['as_of'],'trade_id':tid}; published.append(t); update(results=copy.deepcopy(published)); t['notification']=alerts.signal(t); update(results=copy.deepcopy(published),notification=t['notification']);
                if len(published)>=max(1,min(5,int(os.getenv('SCAN_MAX_SIGNALS','3')))):break
            except Exception:errors.append(d['symbol']+': final verification unavailable')
        update(state='done',errors=errors,finished=time.time(),qualified_before_recheck=len(candidates),rejections=dict(rejects),watchlist=near[:])
    except Exception as e:update(state='error',errors=['Scan interrupted: '+type(e).__name__],finished=time.time())
