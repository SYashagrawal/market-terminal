import os,sqlite3,json,time,hashlib,threading
from contextlib import contextmanager
import pandas as pd
@contextmanager
def db():
    path=os.getenv('JOURNAL_PATH','journal.sqlite3'); os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
    c=sqlite3.connect(path,timeout=15); c.row_factory=sqlite3.Row
    try:
        c.execute('CREATE TABLE IF NOT EXISTS journal (id TEXT PRIMARY KEY, payload TEXT NOT NULL)'); yield c; c.commit()
    finally:c.close()
def list_rows():
    with db() as c:return [json.loads(r['payload']) for r in c.execute('SELECT payload FROM journal ORDER BY rowid DESC')]
def get_row(id):
    """Primary-key lookup; avoids parsing the whole table."""
    with db() as c:
        x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
    return json.loads(x[0]) if x else None
def open_rows():
    """Confirmed positions not yet closed. SQL prefilter skips hypothetical/paper rows before JSON parsing."""
    with db() as c:
        rows=[json.loads(x[0]) for x in c.execute("SELECT payload FROM journal WHERE payload LIKE '%\"actual\": {%' ORDER BY rowid DESC")]
    return [r for r in rows if r.get('actual') and r['actual'].get('exit') is None]
def update_excursion(id,move):
    """Persist maximum favourable / adverse price move (price units, side-adjusted) so restarts do not reset them.
    Stored at top level (not inside 'actual') so it can never invalidate close/review comparisons."""
    import math
    if not math.isfinite(move):return None
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]); m=r.get('mfe') or {'peak_move':0.0,'trough_move':0.0}
        peak=max(m['peak_move'],move); trough=min(m['trough_move'],move)
        if peak==m['peak_move'] and trough==m['trough_move'] and r.get('mfe'):return m
        r['mfe']={'peak_move':peak,'trough_move':trough,'updated':time.time()};save(c,r);return r['mfe']
def save(c,r):c.execute('INSERT OR REPLACE INTO journal VALUES (?,?)',(r['id'],json.dumps(r,allow_nan=False)))
def record(kind,symbol,exchange,interval,s,stamp,publication=None):
    if s['direction']=='WAIT':return None
    key=hashlib.sha256(f'{kind}:{symbol}:{exchange}:{interval}:{stamp}:{s["direction"]}'.encode()).hexdigest()[:24]
    if publication is not None:
        key=hashlib.sha256(f"{key}:{publication}".encode()).hexdigest()[:24]
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT payload FROM journal WHERE id=?',(key,)).fetchone()
        if old:return key
        # One open hypothetical setup per instrument/timeframe.
        for x in c.execute('SELECT payload FROM journal'):
            r=json.loads(x[0]);
            if (r['kind'],r['symbol'],r['exchange'])==(kind,symbol,exchange) and r.get('actual') and r['actual'].get('exit') is None:return None
            if publication is None and (r['kind'],r['symbol'],r['exchange'],r['interval'])==(kind,symbol,exchange,interval) and r['status'] in ('PENDING','OPEN') and not r.get('actual'):return r['id']
        new_quote_sim=kind=='crypto' and (s.get('research') or {}).get('model_version') in ('entry_quote_v1','short_duration_v2') and s.get('entry_quote_at') is not None
        save(c,dict(id=key,simulation_interval='1min' if new_quote_sim else interval,simulation_method='Quote estimate, completed one-minute candles; ambiguous entry minute excluded' if new_quote_sim else 'Original candle entry touch',kind=kind,symbol=symbol,exchange=exchange,interval=interval,created=time.time(),as_of=stamp,direction=s['direction'],entry=s['entry'],stop=s['stop'],target=s['target'],status='OPEN' if new_quote_sim else 'PENDING',result_R=None,actual=None,last_checked=None,research=s.get("research",{}),technical_score=s.get("technical_score"),technical_checks=s.get("technical_checks",{}),strategy=s.get("strategy"),trend_alignment=s.get("trend_alignment"),estimated_round_trip_cost_R=s.get("estimated_round_trip_cost_R")))
    return key
def advance(kind,symbol,exchange,interval,d,seconds):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        for x in list(c.execute('SELECT payload FROM journal')):
            r=json.loads(x[0]);
            if (r['kind'],r['symbol'],r['exchange'],r.get('simulation_interval',r['interval']))!=(kind,symbol,exchange,interval) or r['status'] not in ('PENDING','OPEN'):continue
            start=max(r['created'],r['last_checked'] or 0)
            quote_sim=r.get('simulation_interval')=='1min' and r.get('simulation_method','').startswith('Quote estimate')
            if len(d) and d.datetime.iloc[0].timestamp()>start+seconds*(1 if quote_sim else 2) and kind=='crypto':r['status']='DATA_GAP';save(c,r);continue
            for b in d.itertuples():
                ts=b.datetime.timestamp()
                side=1 if r['direction']=='LONG' else -1; risk=abs(r['entry']-r['stop'])
                if ts<start:
                    if quote_sim and r['last_checked'] is None and ts<r['created']<ts+seconds:
                        # The entry minute includes pre-signal prices. Never infer ordering.
                        r['last_checked']=ts+seconds
                        if (b.low<=r['stop'] or b.high>=r['target']) if side==1 else (b.high>=r['stop'] or b.low<=r['target']):r['status']='AMBIGUOUS';break
                    continue
                if quote_sim and r['last_checked'] is not None and ts>r['last_checked']+.001:r['status']='DATA_GAP';break
                r['last_checked']=ts+seconds
                short_horizon=quote_sim and r.get('research',{}).get('model_version')=='short_duration_v2'
                horizon=1800 if short_horizon else 24*{'5min':300,'15min':900,'1h':3600,'1day':86400}.get(r['interval'],seconds) if quote_sim else seconds*24
                if (ts+seconds>r['created']+horizon if short_horizon else ts>=r['created']+horizon):
                    r['status']='EXPIRED' if r['status']=='PENDING' else 'TIMEOUT';break
                if r['status']=='PENDING':
                    if not b.low<=r['entry']<=b.high:continue
                    r['status']='OPEN'
                    # Entry and barrier in same candle: ordering unknown, conservative stop / ambiguous target.
                    if (b.low<=r['stop'] if side==1 else b.high>=r['stop']):r.update(status='STOP',result_R=-1);break
                    if (b.high>=r['target'] if side==1 else b.low<=r['target']):r['status']='AMBIGUOUS';break
                    continue
                if quote_sim and (b.low<=r['stop'] and b.high>=r['target'] if side==1 else b.high>=r['stop'] and b.low<=r['target']):
                    r['status']='AMBIGUOUS';break
                if (b.low<=r['stop'] if side==1 else b.high>=r['stop']):
                    out=min(r['stop'],b.open) if side==1 else max(r['stop'],b.open);r.update(status='STOP',result_R=side*(out-r['entry'])/risk);break
                if (b.high>=r['target'] if side==1 else b.low<=r['target']):r.update(status='TARGET',result_R=3);break
            save(c,r)
_refresh_lock=threading.Lock();_group_last={}
def pending_groups():
    keys={(r['kind'],r['symbol'],r['exchange'],r.get('simulation_interval',r['interval'])) for r in list_rows() if r['status'] in ('PENDING','OPEN')}
    with _refresh_lock:
        for k in list(_group_last):
            if k not in keys:_group_last.pop(k,None)
        return sorted(keys,key=lambda k:(_group_last.get(k,0),k))
def mark_group_checked(k):
    with _refresh_lock:_group_last[k]=time.time()

def actual(id,entry,exit,notes):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]);
        if r.get('research',{}).get('paper_only'):raise ValueError('Paper-only observation; not an entry recommendation')
        side=1 if r['direction']=='LONG' else -1; risk=abs(r['entry']-r['stop']); previous=r.get('actual') or {};
        if previous.get('exit') is not None:raise ValueError('Position already closed; history is preserved')
        if previous and previous.get('entry')!=entry and previous.get('partials'):raise ValueError('Cannot edit entry after partial fills')
        if previous.get('partials') and previous.get('exit') is not None:raise ValueError('Cannot edit entry or reopen after partial fills')
        r['actual']={'confirmed_at':previous.get('confirmed_at',time.time()) if previous.get('entry')==entry and previous.get('exit') is None else time.time(),'entry':entry,'exit':exit,'notes':notes,'source':'MANUAL_UNVERIFIED','entry_deviation_R':side*(entry-r['entry'])/risk,'gross_R':side*(exit-entry)/risk if exit is not None else None,'entry_matches_plan':abs(entry-r['entry'])<=risk*.05,'exit_matches_target':abs(exit-r['target'])<=risk*.05 if exit is not None else None,'exit_matches_stop':abs(exit-r['stop'])<=risk*.05 if exit is not None else None}
        if previous.get('partials'):
            r['actual']['partials']=previous['partials']; booked=sum(f['fraction'] for f in previous['partials'])
            if exit is not None:r['actual']['gross_R']=sum(f['fraction']*side*(f['price']-entry)/risk for f in previous['partials'])+(1-booked)*side*(exit-entry)/risk
        if exit is not None:r['actual']['closed_at']=time.time()
        save(c,r);return r

def store_review(id, expected, review):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return False
        r=json.loads(x[0])
        if r.get('actual')!=expected or expected.get('exit') is not None:return False
        history=r.setdefault('position_reviews',[])
        if not history or history[-1]['action']!=review['action'] or history[-1]['reasons']!=review['reasons']:
            history.append(review);r['position_reviews']=history[-200:]
        r['latest_review']=review;save(c,r);return True


def partial(id,price,fraction,fill_id):
    import math
    if not math.isfinite(price) or not math.isfinite(fraction) or price<=0 or not 0<fraction<=1:raise ValueError('Invalid partial fill')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]);a=r.get('actual')
        if not a:raise ValueError('Confirm actual entry first')
        fills=a.setdefault('partials',[])
        for f in fills:
            if f['id']==fill_id:
                if f['price']!=price or f['fraction']!=fraction:raise ValueError('Fill ID already used')
                return r
        if a.get('exit') is not None:raise ValueError('Position already closed')
        total=sum(f['fraction'] for f in fills)+fraction
        if total>1+1e-8:raise ValueError('Partial fills exceed original position')
        fills.append(dict(id=fill_id,price=price,fraction=fraction,at=time.time()))
        if total>=1-1e-8:
            side=1 if r['direction']=='LONG' else -1; risk=abs(r['entry']-r['stop'])
            a.update(closed_at=time.time(),exit=sum(f['price']*f['fraction'] for f in fills),gross_R=sum(f['fraction']*side*(f['price']-a['entry'])/risk for f in fills))
        save(c,r);return r


def close_at_quote(id,expected,price,stamp):
    import math
    if not math.isfinite(price) or price<=0 or not 0<=time.time()-stamp<=15:raise ValueError('Fresh quote required')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]);a=r.get('actual')
        if a and a.get('exit') is not None:return r
        if not a or a!=expected:raise ValueError('Position changed; refresh')
        if not 0<=time.time()-stamp<=15:raise ValueError('Quote expired while saving; retry')
        side=1 if r['direction']=='LONG' else -1; risk=abs(float(r['entry'])-float(r['stop']));entry=float(a['entry']);fills=a.get('partials') or []
        if not math.isfinite(risk) or risk<=0:raise ValueError('Invalid original stop distance; journal unchanged')
        gross=sum(f['fraction']*side*(f['price']-entry)/risk for f in fills)+(1-sum(f['fraction'] for f in fills))*side*(price-entry)/risk
        a.update(exit=price,closed_at=time.time(),exit_quote_at=stamp,exit_source='QUOTE_ESTIMATE_NOT_BROKER_FILL',gross_R=gross,exit_matches_target=abs(price-r['target'])<=risk*.05,exit_matches_stop=abs(price-r['stop'])<=risk*.05)
        save(c,r);return r


def reconcile_exit(id,price):
    import math
    if not math.isfinite(price) or price<=0:raise ValueError('Invalid execution price')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:raise ValueError('Journal record missing')
        r=json.loads(x[0]);a=r.get('actual') or {}
        if a.get('exit_source')!='QUOTE_ESTIMATE_NOT_BROKER_FILL':raise ValueError('Only quote-estimated closures can be reconciled')
        side=1 if r['direction']=='LONG' else -1;risk=abs(r['entry']-r['stop']);entry=a['entry'];fills=a.get('partials',[])
        a['estimated_exit']=a['exit'];a['exit']=price;a['exit_source']='MANUAL_UNVERIFIED';a['reconciled_at']=time.time();a['gross_R']=sum(f['fraction']*side*(f['price']-entry)/risk for f in fills)+(1-sum(f['fraction'] for f in fills))*side*(price-entry)/risk
        a['exit_matches_target']=abs(price-r['target'])<=risk*.05;a['exit_matches_stop']=abs(price-r['stop'])<=risk*.05
        save(c,r);return r
