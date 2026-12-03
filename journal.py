import os,sqlite3,json,time,hashlib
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
def save(c,r):c.execute('INSERT OR REPLACE INTO journal VALUES (?,?)',(r['id'],json.dumps(r,allow_nan=False)))
def record(kind,symbol,exchange,interval,s,stamp):
    if s['direction']=='WAIT':return None
    key=hashlib.sha256(f'{kind}:{symbol}:{exchange}:{interval}:{stamp}:{s["direction"]}'.encode()).hexdigest()[:24]
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT payload FROM journal WHERE id=?',(key,)).fetchone()
        if old:return key
        # One open hypothetical setup per instrument/timeframe.
        for x in c.execute('SELECT payload FROM journal'):
            r=json.loads(x[0]);
            if (r['kind'],r['symbol'],r['exchange'],r['interval'])==(kind,symbol,exchange,interval) and r['status'] in ('PENDING','OPEN'):return r['id']
        save(c,dict(id=key,kind=kind,symbol=symbol,exchange=exchange,interval=interval,created=time.time(),as_of=stamp,direction=s['direction'],entry=s['entry'],stop=s['stop'],target=s['target'],scalp_plan=s.get('scalp_plan'),estimated_cost_R=s.get('estimated_round_trip_cost_R',0),status='PENDING',result_R=None,actual=None,last_checked=None))
    return key
def advance(kind,symbol,exchange,interval,d,seconds):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        for x in list(c.execute('SELECT payload FROM journal')):
            r=json.loads(x[0]);
            if (r['kind'],r['symbol'],r['exchange'],r['interval'])!=(kind,symbol,exchange,interval) or r['status'] not in ('PENDING','OPEN'):continue
            start=max(r['created'],r['last_checked'] or 0)
            if len(d) and d.datetime.iloc[0].timestamp()>start+seconds*2 and kind=='crypto':r['status']='DATA_GAP';save(c,r);continue
            for b in d.itertuples():
                ts=b.datetime.timestamp()
                if ts<start:continue
                side=1 if r['direction']=='LONG' else -1; risk=abs(r['entry']-r['stop']); r['last_checked']=ts+seconds
                if ts>r['created']+seconds*24:
                    r['status']='EXPIRED' if r['status']=='PENDING' else 'TIMEOUT';break
                if r['status']=='PENDING':
                    if not b.low<=r['entry']<=b.high:continue
                    r['status']='OPEN'
                    # Entry and barrier in same candle: ordering unknown, conservative stop / ambiguous target.
                    if (b.low<=r['stop'] if side==1 else b.high>=r['stop']):r.update(status='STOP',result_R=-1);break
                    if (b.high>=r['target'] if side==1 else b.low<=r['target']):r['status']='AMBIGUOUS';break
                    continue
                if (b.low<=r['stop'] if side==1 else b.high>=r['stop']):
                    out=min(r['stop'],b.open) if side==1 else max(r['stop'],b.open);r.update(status='STOP',result_R=side*(out-r['entry'])/risk);break
                if (b.high>=r['target'] if side==1 else b.low<=r['target']):r.update(status='TARGET',result_R=3);break
            save(c,r)
def actual(id,entry,exit,notes):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]);side=1 if r['direction']=='LONG' else -1; risk=abs(r['entry']-r['stop']); previous=r.get('actual') or {};
        if previous and previous.get('entry')!=entry and previous.get('partials'):raise ValueError('Cannot edit entry after partial fills')
        if previous.get('partials') and previous.get('exit') is not None:raise ValueError('Cannot edit entry or reopen after partial fills')
        r['actual']={'confirmed_at':previous.get('confirmed_at',time.time()) if previous.get('entry')==entry and previous.get('exit') is None else time.time(),'entry':entry,'exit':exit,'notes':notes,'source':'MANUAL_UNVERIFIED','entry_deviation_R':side*(entry-r['entry'])/risk,'gross_R':side*(exit-entry)/risk if exit is not None else None,'entry_matches_plan':abs(entry-r['entry'])<=risk*.05,'exit_matches_target':abs(exit-r['target'])<=risk*.05 if exit is not None else None,'exit_matches_stop':abs(exit-r['stop'])<=risk*.05 if exit is not None else None}
        if previous.get('partials'):
            r['actual']['partials']=previous['partials']; booked=sum(f['fraction'] for f in previous['partials'])
            if exit is not None:r['actual']['gross_R']=sum(f['fraction']*side*(f['price']-entry)/risk for f in previous['partials'])+(1-booked)*side*(exit-entry)/risk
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
        old=r.get('latest_review') or {}
        for k in ('peak_R','suggested_stop'):
            if review.get(k) is None and old.get(k) is not None:review[k]=old[k]
        r['latest_review']=review;save(c,r);return True


def partial(id,price,fraction,fill_id):
    import math
    if not math.isfinite(price) or not math.isfinite(fraction) or price<=0 or not 0<fraction<=1:raise ValueError('Invalid partial fill')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); x=c.execute('SELECT payload FROM journal WHERE id=?',(id,)).fetchone()
        if not x:return None
        r=json.loads(x[0]);a=r.get('actual')
        if not a or not r.get('scalp_plan'):raise ValueError('Confirm scalp entry first')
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
            a.update(exit=sum(f['price']*f['fraction'] for f in fills),gross_R=sum(f['fraction']*side*(f['price']-a['entry'])/risk for f in fills))
        save(c,r);return r
