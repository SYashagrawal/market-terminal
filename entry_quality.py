"""Experimental readiness layer. Never changes baseline technical qualification."""
import math,time
from strategy import features

def levels(d,iv):
    """Confirmed pivots only; heuristic zones, not predictions."""
    if d is None or len(d)<25:return []
    x=d.tail(200).reset_index(drop=True); a=float(features(d).iloc[-1].atr)
    if not math.isfinite(a) or a<=0:return []
    tf={'1min':4,'5min':9,'15min':13,'1h':18,'4h':23,'1day':25}.get(iv,8)
    out=[]
    for side,col in [('resistance','high'),('support','low')]:
        piv=[]
        for i in range(2,len(x)-2):
            v=float(x[col].iloc[i]); w=x[col].iloc[i-2:i+3]
            if v!=(w.max() if col=='high' else w.min()):continue
            rejection=(v-float(x.low.iloc[i:i+3].min()) if col=='high' else float(x.high.iloc[i:i+3].max())-v)/a
            volume=float(x.volume.iloc[i]) if 'volume' in x else 0
            avg=float(x.volume.iloc[max(0,i-20):i].mean()) if 'volume' in x else 0
            ratio=volume/avg if avg>0 and math.isfinite(volume) else 0
            piv.append((v,i,rejection,ratio))
        groups=[]
        for row in sorted(piv):
            if groups and abs(row[0]-sum(z[0] for z in groups[-1])/len(groups[-1]))<=.25*a:groups[-1].append(row)
            else:groups.append([row])
        for g in groups:
            chronological=sorted(g,key=lambda z:z[1]); independent=[]
            for z in chronological:
                if not independent or z[1]-independent[-1][1]>=3:independent.append(z)
            n=len(independent);p=sum(z[0] for z in independent)/n
            strength=tf+min(15,5*n)+min(20,10*max(z[2] for z in independent))+min(15,7.5*max(z[3] for z in independent))+10*max(z[1] for z in independent)/len(x)
            out.append(dict(kind=side,low=p-.15*a,high=p+.15*a,touches=n,timeframe=iv,strength=round(strength,1)))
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
    # Strength incorporates timeframe, rejection, touches, volume, recency and confluence.
    for z in zones:
        confluence={other['timeframe'] for other in zones if other['kind']==z['kind'] and other['timeframe']!=z['timeframe'] and other['low']<=z['high'] and other['high']>=z['low']}
        z['strength']=round(min(100,z['strength']+min(10,5*len(confluence))),1)
    barriers=[z for z in zones if z['strength']>=55 and z['kind']==('resistance' if side==1 else 'support') and (z['high']>=entry if side==1 else z['low']<=entry)]
    room=min((max(0,side*((z['low'] if side==1 else z['high'])-entry)) for z in barriers),default=None)
    blocking=room is not None and room<abs(target-entry)
    # A freshly confirmed break may clear a zone only when executable price is beyond it.
    atr5=r.get('atr5_pct'); atr5=100*atr/p if iv=='5min' else atr5
    if not pattern:reasons.append('Waiting for confirmed entry pattern')
    if not momentum:reasons.append('Waiting for directional momentum confirmation')
    if extension:reasons.append('Price extended — wait for pullback or retest')
    if blocking:reasons.append('Strong support/resistance obstructs near-term target')
    
    if atr5 is not None and atr5>=1.2:reasons.append('Extreme 5-minute volatility relative to fixed stop')
    if atr5 is None:r.setdefault('warnings',[]).append('5-minute ATR unavailable; primary timeframe ATR used for caution')
    if atr5 is None and iv=='15min' and 100*atr/p>=2.0:reasons.append('Elevated primary timeframe volatility; 5-minute ATR unavailable')
    if s.get('entry_spread_pct',0)>.15:reasons.append('Wide executable spread')
    if not 0<=time.time()-float(s.get('entry_quote_at',0))<=30:reasons.append('Executable quote needs refresh')
    opposite=[z for z in zones if z['strength']>=55 and z['kind']==('support' if side==1 else 'resistance') and (z['high']<entry if side==1 else z['low']>entry)]
    nearest=min(opposite,key=lambda z:abs(entry-(z['high'] if side==1 else z['low'])),default=None)
    struct=abs(entry-(nearest['low'] if side==1 else nearest['high']))/entry*100 if nearest else None
    if struct is not None and struct>100*risk/entry:r.setdefault('warnings',[]).append('Fixed stop may be inside nearest structural zone')
    r.update(category='ENTRY READY' if not reasons else 'PREPARE ENTRY' if pattern or momentum else 'WATCHING',readiness_reasons=reasons,entry_pattern=pattern or 'Not confirmed',momentum_stage='Exhausted / extended' if extension else 'Accelerating / confirmed' if momentum else 'Developing / weak',support_resistance=sorted(zones,key=lambda z:abs(entry-(z['low']+z['high'])/2))[:12],room_to_barrier_pct=round(100*room/entry,4) if room is not None else None,structural_stop_distance_pct=round(struct,4) if struct is not None else None,readiness_model='quality_v2',recommendation='Entry conditions confirmed — review risk' if not reasons else 'Wait — '+reasons[0])
    r['upcoming_setup']='Watch for resistance rejection or confirmed breakout' if side==1 and blocking else 'Watch for support rejection or confirmed breakdown' if side==-1 and blocking else 'Watch for momentum confirmation'
    r['setup_assessed_at']=time.time()
    if pattern:r['pattern_summary']=pattern+' — confirmed by entry rules'
    return r
