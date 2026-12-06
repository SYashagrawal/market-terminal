"""Experimental readiness layer. Never changes baseline technical qualification."""
import math,time
from strategy import features

def levels(d,iv):
    if d is None or len(d)<25:return []
    x=d.tail(100).reset_index(drop=True); a=float(features(d).iloc[-1].atr)
    if not math.isfinite(a) or a<=0:return []
    out=[]
    for side,col in [('resistance','high'),('support','low')]:
        piv=[]
        for i in range(2,len(x)-2):
            v=float(x[col].iloc[i]); w=x[col].iloc[i-2:i+3]
            if v==(w.max() if col=='high' else w.min()):piv.append(v)
        groups=[]
        for v in sorted(piv):
            if groups and abs(v-sum(groups[-1])/len(groups[-1]))<=.25*a:groups[-1].append(v)
            else:groups.append([v])
        for g in groups:
            p=sum(g)/len(g);out.append(dict(kind=side,low=p-.15*a,high=p+.15*a,touches=len(g),timeframe=iv))
    return out

def assess(s,d,iv,frames=None):
    r=s.setdefault('research',{}); frames=frames or {}; reasons=[]
    side=1 if s['direction']=='LONG' else -1; entry=float(s['entry']); stop=float(s['stop']); target=float(s['target']); risk=abs(entry-stop)
    f=features(d); a,b=f.iloc[-1],f.iloc[-2]; atr=float(a.atr); p=float(a.close)
    if not math.isfinite(atr) or atr<=0:raise ValueError('ATR unavailable')
    old=f.iloc[-22:-2]; hi=float(old.high.max());lo=float(old.low.min()); level=hi if side==1 else lo
    directional=side*(p-float(a.open))>0 and side*(p-float(b.close))>0
    improving=side*(float(a.macd)-float(b.macd))>0
    breakout=side*(p-level)>0 and side*(float(b.close)-level)<=0 and directional
    retest=side*(float(b.close)-level)>0 and abs(float(a.low if side==1 else a.high)-level)<=.6*atr and side*(p-level)>0 and directional
    ema=float(a.ema20); pullback=side*(ema-float(a.ema50))>0 and (float(a.low)<=ema+.3*atr if side==1 else float(a.high)>=ema-.3*atr) and side*(p-ema)>0 and directional and improving
    sweep=(float(a.low)<lo and p>lo if side==1 else float(a.high)>hi and p<hi) and directional and improving
    pattern=next((name for name,ok in [('Liquidity sweep / fakeout',sweep),('Breakout retest',retest),('Trend pullback',pullback),('Fresh breakout',breakout)] if ok),None)
    if not pattern and s.get('technical_checks',{}).get('Strategy trigger') and directional and improving:pattern=s.get('strategy','Directional setup')
    momentum=directional and (improving or (breakout and side*float(a.macd)>0 and float(a.volume_ratio)>=1.2))
    extension=side*(entry-ema)>1.8*atr or side*(entry-p)>.5*risk or side*(entry-p)>.5*atr
    zones=[]
    for name,df in {**frames,iv:d}.items():
        try:zones.extend(levels(df,name))
        except Exception:continue
    # Only repeated local levels or a higher-timeframe repeated level restrict entry.
    barriers=[z for z in zones if z['touches']>=2 and z['kind']==('resistance' if side==1 else 'support') and (z['high']>=entry if side==1 else z['low']<=entry)]
    room=min((max(0,side*((z['low'] if side==1 else z['high'])-entry)) for z in barriers),default=None)
    blocking=room is not None and room<min(abs(target-entry),1.5*risk)
    # A freshly confirmed break may clear a zone only when executable price is beyond it.
    atr5=r.get('atr5_pct'); atr5=100*atr/p if iv=='5min' else atr5
    if not pattern:reasons.append('Waiting for confirmed entry pattern')
    if not momentum:reasons.append('Waiting for directional momentum confirmation')
    if extension:reasons.append('Price extended — wait for pullback or retest')
    if blocking:reasons.append('Strong support/resistance obstructs near-term target')
    elif room is not None and room<abs(target-entry):r.setdefault('warnings',[]).append('Strong level lies before full target; assess breakout potential')
    if atr5 is not None and atr5>=1.2:reasons.append('Extreme 5-minute volatility relative to fixed stop')
    if atr5 is None:r.setdefault('warnings',[]).append('5-minute ATR unavailable; primary timeframe ATR used for caution')
    if atr5 is None and iv=='15min' and 100*atr/p>=2.0:reasons.append('Elevated primary timeframe volatility; 5-minute ATR unavailable')
    if s.get('entry_spread_pct',0)>.15:reasons.append('Wide executable spread')
    if not 0<=time.time()-float(s.get('entry_quote_at',0))<=30:reasons.append('Executable quote needs refresh')
    opposite=[z for z in zones if z['touches']>=2 and z['kind']==('support' if side==1 else 'resistance') and (z['high']<entry if side==1 else z['low']>entry)]
    nearest=min(opposite,key=lambda z:abs(entry-(z['high'] if side==1 else z['low'])),default=None)
    struct=abs(entry-(nearest['low'] if side==1 else nearest['high']))/entry*100 if nearest else None
    if struct is not None and struct>100*risk/entry:r.setdefault('warnings',[]).append('Fixed stop may be inside nearest structural zone')
    r.update(category='ENTRY READY' if not reasons else 'PREPARE ENTRY' if pattern or momentum else 'WATCHING',readiness_reasons=reasons,entry_pattern=pattern or 'Not confirmed',momentum_stage='Exhausted / extended' if extension else 'Accelerating / confirmed' if momentum else 'Developing / weak',support_resistance=sorted(zones,key=lambda z:abs(entry-(z['low']+z['high'])/2))[:12],room_to_barrier_pct=round(100*room/entry,4) if room is not None else None,structural_stop_distance_pct=round(struct,4) if struct is not None else None,readiness_model='quality_v1',recommendation='Entry conditions confirmed — review risk' if not reasons else 'Wait — '+reasons[0])
    if pattern:r['pattern_summary']=pattern+' — confirmed by entry rules'
    return r
