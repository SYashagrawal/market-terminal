"""Independent, unvalidated research strategies. No probability or profit claims."""
import math, os
import numpy as np
import pandas as pd
from engine import strict_indicators

def features(df):
    d=strict_indicators(df); c=d.close
    d['bb_width']=4*c.rolling(20).std()/c.rolling(20).mean()
    d['bb_floor']=d.bb_width.shift().rolling(60).quantile(.25)
    d['prev_width']=d.bb_width.shift(1)
    d['ema_slope']=d.ema20-d.ema20.shift(3)
    d['prev_high']=d.high.shift(1); d['prev_low']=d.low.shift(1)
    d['prev_close']=c.shift(1); d['prev_macd']=d.macd.shift(1)
    d['old_res']=d.high.shift(3).rolling(20).max(); d['old_sup']=d.low.shift(3).rolling(20).min()
    d['two_close']=c.shift(2); d['two_high']=d.high.shift(2); d['two_low']=d.low.shift(2)
    return d

def decide(r,h,sentiment=None,fundamental=None,kind='crypto',tick=None):
    p,a=float(r.close),float(r.atr); choices=[]
    minimum=max(6,min(10,int(os.getenv('SIGNAL_MIN_TESTS','6'))))
    for side in ([1] if kind=='stock' else [1,-1]):
        trend=side*(r.ema20-r.ema50)>0 and side*(h.ema20-h.ema50)>0
        momentum=side*r.macd>0; improving=side*(r.macd-r.prev_macd)>0
        breakout=p>r.resistance if side==1 else p<r.support
        level=r.old_res if side==1 else r.old_sup
        retest=side*(r.two_close-level)>0 and abs((r.prev_low if side==1 else r.prev_high)-level)<=.6*a and side*(p-level)>0
        reversal=(r.low<=r.support+.35*a if side==1 else r.high>=r.resistance-.35*a) and side*(p-r.open)>0 and improving
        pullback=(r.low<=r.ema20+.3*a if side==1 else r.high>=r.ema20-.3*a) and side*(p-r.ema20)>0 and side*(p-r.prev_close)>0
        directional=side*(p-r.open)>0 and side*(p-r.prev_close)>0
        rsi=(48<=r.rsi<=76 if side==1 else 24<=r.rsi<=52)
        entry=p; risk=.005*p if kind=='crypto' else 1.5*a
        if tick and float(tick)>0 and math.isfinite(risk):
            t=float(tick);entry=round(p/t)*t;risk=math.ceil(risk/t)*t
        stop=entry-side*risk;target=entry+side*3*risk
        barrier=r.range_high if side==1 else r.range_low
        common={'Valid price levels':bool(math.isfinite(risk) and risk>0 and min(entry,stop,target)>0), 'Volatility acceptable':bool(p>0 and .001<=a/p<=.05), 'Not extended':bool(abs(p-r.ema20)<=3*a), 'Room to target':bool(side*(barrier-entry)<=0 or side*(barrier-target)>=0), 'News not opposing':bool(sentiment is None or sentiment*side>=-.1), 'Fundamentals not opposing':bool(fundamental is None or fundamental*side>=0)}
        strategies={
          'Trend continuation':{'Trend aligned':trend,'ADX >= 20':r.adx>=20,'Momentum aligned':momentum,'RSI':rsi,'Directional candle':directional,'Relative volume >= 1.1':r.volume_ratio>=1.1},
          'Breakout retest':{'Trend aligned':trend,'Retest confirmed':retest,'Momentum recovering':improving,'RSI':rsi,'Relative volume >= 1.0':r.volume_ratio>=1},
          'Trend pullback':{'Trend aligned':trend,'Pullback confirmed':pullback,'Momentum recovering':improving,'ADX >= 18':r.adx>=18,'RSI':rsi,'Relative volume >= 0.9':r.volume_ratio>=.9},
          'Structure reversal':{'Reversal confirmed':reversal,'Opposing trend not strong':side*(h.ema20-h.ema50)>=-h.atr,'Momentum recovering':improving,'Relative volume >= 1.3':r.volume_ratio>=1.3,'Directional candle':directional},
          'Momentum':{'Trend aligned':trend,'Momentum aligned':momentum and improving,'Breakout':breakout,'RSI':rsi,'Relative volume >= 1.3':r.volume_ratio>=1.3},
          'Volatility squeeze':{'Prior compression':r.prev_width<=r.bb_floor*1.5,'Breakout':breakout,'Trend aligned':trend,'Relative volume >= 1.2':r.volume_ratio>=1.2,'Momentum aligned':momentum}}
        # Ten independent, equally weighted technical checks; not a probability model.
        triggers={'Trend continuation':trend and directional,
                  'Breakout retest':retest,'Trend pullback':pullback,
                  'Structure reversal':reversal,'Momentum':momentum and improving and directional,
                  'Volatility squeeze':r.prev_width<=r.bb_floor*1.5 and breakout}
        local=side*(r.ema20-r.ema50)>0
        higher=side*(h.ema20-h.ema50)>0
        market_trend='BULLISH' if h.ema20>h.ema50 else 'BEARISH' if h.ema20<h.ema50 else 'SIDEWAYS'
        hard={'Valid price levels':common['Valid price levels'],
              'Finite technical inputs':a>0 and all(math.isfinite(float(v)) for v in (p,a,r.ema20,r.ema50,h.ema20,h.ema50,r.macd,r.prev_macd,r.rsi,r.adx,r.volume_ratio,r.range_high,r.range_low,r.open,r.prev_close)),
              'Volatility within broad safety range':bool(p>0 and .0003<=a/p<=.10),
              'News not opposing':common['News not opposing'],
              'Fundamentals not opposing':common['Fundamentals not opposing']}
        for name,g in strategies.items():
            checks={'Strategy trigger':triggers[name], 'Local trend aligned':local,
                    'Higher timeframe aligned':higher, 'Momentum aligned or improving':momentum or improving,
                    'RSI controlled':rsi, 'Relative volume >= 0.9':r.volume_ratio>=.9,
                    'ADX >= 18':r.adx>=18,'Not extended':common['Not extended'],
                    'Room to target':common['Room to target'],'Directional candle':directional}
            checks={k:bool(v) for k,v in checks.items()}
            hard={k:bool(v) for k,v in hard.items()}
            n=sum(checks.values()); ok=all(v for k,v in hard.items() if kind!='crypto' or k in ('Valid price levels','Finite technical inputs')) and n>=minimum
            choices.append(dict(name=name,side=side,entry=entry,stop=stop,target=target,checks=checks,hard=hard,n=n,ok=ok,trigger=bool(triggers[name]),market_trend=market_trend,alignment='WITH TREND' if higher else 'COUNTER TREND' if market_trend!='SIDEWAYS' else 'NEUTRAL',specific=sum(bool(v) for v in g.values())/len(g)))
    choices.sort(key=lambda x:(x['ok'],x['n'],x['trigger'],x['specific']),reverse=True)
    x=choices[0]; ok=x['ok']; side=x['side']; n=x['n']; gates={**x['checks'],**x['hard']}
    failed=[k for k,v in gates.items() if not v]
    return dict(direction=('LONG' if side==1 else 'SHORT') if ok else 'WAIT',strategy=x['name'] if x['trigger'] else 'General technical candidate',entry=x['entry'] if ok else None,stop=x['stop'] if ok else None,target=x['target'] if ok else None,risk_reward=3 if ok else None,score=n,technical_score=n,technical_total=10,technical_score_pct=n*10,technical_checks=x['checks'],hard_checks={k:v for k,v in x['hard'].items() if kind!='crypto' or k in ('Valid price levels','Finite technical inputs')},advisory_checks={k:v for k,v in x['hard'].items() if kind=='crypto' and k not in ('Valid price levels','Finite technical inputs')},minimum_tests=minimum,market_trend=x['market_trend'],trend_alignment=x['alignment'],votes=gates,failed=failed,atr=a,rsi=float(r.rsi),regime='TRENDING' if r.adx>=25 else 'MIXED',strategy_matches=[v['name'] for v in choices if v['ok'] and v['trigger']],strategy_diagnostics={f"{v['name']}:{v['side']}":[k for k,b in v['checks'].items() if not b] for v in choices})

def simulate(d, higher, seconds, hi_seconds, cost_bps=20,kind="crypto"):
    """Technical-only, chronological next-open simulation; no historical spread/news/funding."""
    d=features(d).reset_index(drop=True); h=features(higher).reset_index(drop=True); results=[]; i=120
    while i<len(d)-1:
        now=d.datetime.iloc[i]+pd.Timedelta(seconds=seconds)
        hh=h[h.datetime+pd.Timedelta(seconds=hi_seconds)<=now]
        if len(hh)<120:i+=1;continue
        s=decide(d.iloc[i],hh.iloc[-1],kind=kind); side={'LONG':1,'SHORT':-1,'WAIT':0}[s['direction']]
        if not side:i+=1;continue
        entry=float(d.iloc[i+1].open); risk=.005*entry if kind=='crypto' else abs(s['entry']-s['stop']); stop=entry-side*risk; target=entry+side*3*risk
        if min(stop,target)<=0:i+=1;continue
        end=min(i+24,len(d)-1);out=float(d.iloc[end].close)
        for j in range(i+1,end+1):
            b=d.iloc[j]
            if (b.low<=stop if side==1 else b.high>=stop):out=min(stop,b.open) if side==1 else max(stop,b.open);end=j;break
            if (b.high>=target if side==1 else b.low<=target):out=target;end=j;break
        results.append((s['strategy'],(side*(out-entry)-entry*cost_bps/10000)/risk));i=end+1
    vals=[v for _,v in results]; eq=np.r_[0,np.cumsum(vals)]
    return dict(trades=len(vals),net_R=round(sum(vals),3),win_rate_pct=round(100*sum(v>0 for v in vals)/len(vals),2) if vals else None,max_drawdown_R=round(float(max(np.maximum.accumulate(eq)-eq)),3),by_strategy={k:{'trades':sum(n==k for n,v in results),'net_R':round(sum(v for n,v in results if n==k),3)} for k in sorted(set(n for n,v in results))},scope='V6 technical-only sample; next open, stop-first, 24-bar timeout, assumed costs; not validated live or out-of-sample.')
