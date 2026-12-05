"""Additional research diagnostics; thresholds are provisional, not probabilities."""
import math,time,os
from datetime import datetime
from zoneinfo import ZoneInfo
from strategy import features

def finite(v):
    try:return math.isfinite(float(v))
    except (ValueError,TypeError):return False

def volatility(d):
    try:r=features(d).iloc[-1]; price=float(r.close)
    except (ValueError,KeyError,AttributeError,IndexError,TypeError):return None
    if not finite(r.atr) or price<=0:return None
    return round(100*float(r.atr)/price,4)

def assess(s,d5,d15,btc=None):
    a=volatility(d5) if d5 is not None else None
    b=volatility(d15) if d15 is not None else None
    level='Unknown' if a is None else next((name for lim,name in [(.1,'Very low'),(.3,'Low'),(.5,'Moderate'),(.8,'High'),(1.2,'Very high')] if a<lim),'Extreme')
    checks=s.get('technical_checks',{}); side=1 if s['direction']=='LONG' else -1
    risk_pct=100*abs(s['entry']-s['stop'])/s['entry'] if s.get('entry') and s.get('stop') else None
    context='Unavailable'
    if btc is not None:
        try:
            r=features(btc).iloc[-1]
            if finite(r.ema20) and finite(r.ema50):context='Bullish' if r.ema20>r.ema50 else 'Bearish' if r.ema20<r.ema50 else 'Sideways'
        except (ValueError,KeyError,AttributeError,IndexError,TypeError):pass
    warning=[]
    if level in ('High','Very high','Extreme'):warning.append('Elevated volatility relative to fixed stop')
    if a is None:warning.append('5-minute volatility unavailable')
    if not checks.get('Room to target'):warning.append('Nearby support/resistance may obstruct target')
    if not checks.get('Directional candle'):warning.append('Directional candle not confirmed')
    if context==('Bearish' if side==1 else 'Bullish'):warning.append('Against BTC trend')
    if d5 is not None and a is not None:
        r=features(d5).iloc[-1]; last_range=100*float(r.high-r.low)/float(r.close)
        if a and last_range>2*a:warning.append('Recent candle range exceeds twice ATR')
    else:last_range=None
    category='ENTRY READY'
    if not checks.get('Strategy trigger') or checks.get('Not extended') is False:category='PREPARE ENTRY';warning.append('Entry trigger or price-extension check not confirmed')
    elif level in ('Very high','Extreme','Unknown'):category='HIGH RISK WATCHLIST'
    elif level=='High':category='HIGH RISK'
    if risk_pct and a is not None and a>risk_pct:warning.append('5-minute ATR exceeds planned stop distance')
    if s['direction']=='WAIT':category='WATCHING'
    return dict(category=category,volatility=level,atr5_pct=a,atr15_pct=b,stop_pct=risk_pct,atr_stop_ratio=round(a/risk_pct,3) if a is not None and risk_pct else None,btc_trend=context,latest_candle_range_pct=round(last_range,4) if last_range is not None else None,trigger=bool(checks.get('Strategy trigger')),entry_quality=sum(bool(checks.get(k)) for k in ('Strategy trigger','Not extended','Room to target','Directional candle')),warnings=warning)

def gate(s):
    """Advisory only: never change a qualified direction or price levels."""
    info=s.get('research',{})
    category=info.get('category')
    if s.get('direction')=='WAIT':
        info['recommendation']='Not qualified by original strategy or execution checks'
    elif category in ('PREPARE ENTRY','HIGH RISK WATCHLIST'):
        info['recommendation']='Not recommended for immediate entry — qualified for review'
    elif category=='HIGH RISK':
        info['recommendation']='Caution — qualified, elevated volatility'
    else:
        info['recommendation']='Qualified for manual review'

def cooldown(rows,symbol,kind,exchange,now=None):
    now=time.time() if now is None else now
    return any(r.get('kind')==kind and r.get('symbol')==symbol and r.get('exchange')==exchange and r.get('actual') and r['actual'].get('exit') is not None and (r['actual'].get('gross_R') or 0)<0 and 0<=now-r['actual'].get('closed_at',0)<3600 for r in rows)


def capital_context(rows, now=None):
    now=time.time() if now is None else now
    day=datetime.fromtimestamp(now,ZoneInfo('Asia/Kolkata')).date()
    closed=[r['actual'] for r in rows if r.get('actual') and r['actual'].get('exit') is not None and r['actual'].get('closed_at') and datetime.fromtimestamp(r['actual']['closed_at'],ZoneInfo('Asia/Kolkata')).date()==day and r['actual'].get('gross_R') is not None]
    closed.sort(key=lambda a:a['closed_at'],reverse=True)
    streak=0
    for a in closed:
        if a['gross_R']>=0:break
        streak+=1
    opened=[r for r in rows if r.get('actual') and r['actual'].get('exit') is None]
    warnings=[]
    if streak>=3:warnings.append('Three or more consecutive recorded losses today; pause new real-money entries')
    if len(opened)>=2:warnings.append('Two or more journal positions open; review total exposure')
    if len(opened)>1 and len({r['direction'] for r in opened})==1:warnings.append('Open positions share direction; possible correlated exposure')
    return dict(open_positions=len(opened),consecutive_losses=streak,today_closed=len(closed),today_gross_R=round(sum(a['gross_R'] for a in closed),4),warnings=warnings,scope='Journal records only; no verified account equity or fee data. Not an enforced daily account loss limit.')
