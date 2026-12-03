"""Research-only exit plans. Percentages refer to underlying price, not margin."""
import math, os

def mode_for(kind):
    return os.getenv('CRYPTO_TRADE_MODE','smart').lower() if kind=='crypto' else 'intraday'

def levels(entry, atr, side, tick=None, mode='intraday'):
    if mode not in ('smart','quick','intraday'): raise ValueError('Invalid trade mode')
    risk=1.5*atr if mode=='intraday' else entry*(.005 if mode=='smart' else .0035)
    if tick and float(tick)>0 and math.isfinite(risk):
        t=float(tick); entry=round(entry/t)*t; risk=math.ceil(risk/t)*t
    return entry,risk,entry-side*risk,entry+side*3*risk

def plan(entry,risk,side,mode):
    if mode=='intraday':return None
    return {'mode':mode,'risk_pct':100*risk/entry,'targets':[{'stage':i,'price':entry+side*risk*i,'fraction':f} for i,f in enumerate((.3,.4,.3),1)],'weighted_reward_R':2.0}

def protection(trade,price,cost_R=0):
    a=trade['actual']; side=1 if trade['direction']=='LONG' else -1
    p=trade.get('scalp_plan'); entry=a['entry']; risk=abs(trade.get('entry',entry)-trade['stop'])
    if not p or risk<=0:return None
    progress=side*(price-entry)/risk
    previous=trade.get('latest_review') or {}; peak=max(0,progress,previous.get('peak_R') or 0)
    fills=a.get('partials',[]); booked=sum(f['fraction'] for f in fills); remaining=max(0,1-booked)
    realized=sum(f['fraction']*side*(f['price']-entry)/risk for f in fills)
    # Recommendations, not executed stop changes. Never loosen previous suggested stop.
    locked=side*(trade['stop']-entry)/risk
    if booked>=.3-1e-8:locked=max(locked,cost_R)
    if booked>=.7-1e-8:locked=max(locked,1.0,peak-1.0)
    old=previous.get('suggested_stop')
    if old is not None:locked=max(locked,side*(old-entry)/risk)
    suggested=entry+side*risk*locked
    # Use original signal targets; fills can change actual R.
    touched=sum(t['fraction'] for t in p['targets'] if side*(price-t['price'])>=0)
    due=max(0,min(remaining,touched-booked))
    return dict(peak_R=peak,progress_R=progress,giveback_R=max(0,peak-progress),booked_fraction=booked,remaining_fraction=remaining,realized_partial_R=realized,suggested_stop=suggested,book_due_fraction=due,targets=p['targets'],estimated_cost_R=cost_R)
