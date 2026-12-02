import numpy as np
import pandas as pd

def indicators(df):
    d=df.copy(); c=d.close; h=d.high; l=d.low
    for n in (20,50,100): d[f'ema{n}']=c.ewm(span=n,adjust=False).mean()
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,adjust=False).mean(); loss=(-delta.clip(upper=0)).ewm(alpha=1/14,adjust=False).mean()
    d['rsi']=100-100/(1+gain/loss.replace(0,np.nan)); d.loc[(loss==0)&(gain>0),'rsi']=100; d['rsi']=d.rsi.fillna(50)
    macd=c.ewm(span=12,adjust=False).mean()-c.ewm(span=26,adjust=False).mean(); d['macd']=macd-macd.ewm(span=9,adjust=False).mean()
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1); d['atr']=tr.ewm(alpha=1/14,adjust=False).mean()
    d['resistance']=h.shift().rolling(20).max(); d['support']=l.shift().rolling(20).min()
    d['volume_ratio']=d.volume/d.volume.shift().rolling(20).mean().replace(0,np.nan)
    return d

def signal(r, higher=None, sentiment=None, fundamental=None):
    p=float(r.close); a=float(r.atr); votes={
      'EMA trend': 2 if r.ema20>r.ema50>r.ema100 else -2 if r.ema20<r.ema50<r.ema100 else 0,
      'RSI momentum': 1 if 52<r.rsi<70 else -1 if 30<r.rsi<48 else 0,
      'MACD momentum': 1 if r.macd>0 else -1 if r.macd<0 else 0,
      'Price breakout': 1 if p>r.resistance else -1 if p<r.support else 0}
    if higher is not None: votes['Higher timeframe']=2 if higher.ema20>higher.ema50 else -2 if higher.ema20<higher.ema50 else 0
    if sentiment is not None: votes['News sentiment']=1 if sentiment>.15 else -1 if sentiment<-.15 else 0
    if fundamental is not None: votes['Equity fundamentals']=fundamental
    if pd.notna(r.volume_ratio) and r.volume_ratio>1.3: votes['Volume confirmation']=1 if p>r.ema20 else -1
    score=sum(votes.values()); threshold=5 if higher is not None else 4
    side=1 if score>=threshold and (higher is None or votes['Higher timeframe']>0) else -1 if score<=-threshold and (higher is None or votes['Higher timeframe']<0) else 0
    if not np.isfinite(a) or a<=0 or p<=0 or p-3*a<=0: side=0
    return {'direction':{1:'LONG',-1:'SHORT',0:'WAIT'}[side],'score':score,'votes':votes,'entry':p if side else None,'stop':p-side*1.5*a if side else None,'target':p+side*4.5*a if side else None,'atr':a,'rsi':float(r.rsi),'risk_reward':3 if side else None}

def backtest(df, fee_bps=10):
    d=indicators(df); results=[]; i=100
    while i<len(d)-1:
        s=signal(d.iloc[i]); side={'LONG':1,'SHORT':-1,'WAIT':0}[s['direction']]
        if not side: i+=1; continue
        entry=float(d.iloc[i+1].open); risk=1.5*s['atr']; stop=entry-side*risk; target=entry+side*3*risk
        end=min(i+20,len(d)-1); out=float(d.iloc[end].close)
        for j in range(i+1,end+1):
            b=d.iloc[j]; hit_stop=b.low<=stop if side==1 else b.high>=stop; hit_target=b.high>=target if side==1 else b.low<=target
            if hit_stop: out=min(stop,b.open) if side==1 else max(stop,b.open); end=j; break
            if hit_target: out=target; end=j; break
        results.append((side*(out-entry)-fee_bps/10000*(entry+out))/risk); i=end+1
    equity=np.r_[0,np.cumsum(results)]; dd=np.maximum.accumulate(equity)-equity
    return {'trades':len(results),'win_rate_pct':round(100*np.mean(np.array(results)>0),2) if results else None,'net_R':round(sum(results),2),'max_drawdown_R':round(float(max(dd)),2),'scope':'Legacy technical-only (not strict strategy); next-bar entry, stop-first ambiguity, 20-bar timeout; fee per side; no funding/borrow costs.'}

# Strict strategy: all independent gates must pass; no probability claims.
def strict_indicators(df):
    d=indicators(df); h,l,c=d.high,d.low,d.close
    up=h.diff(); down=-l.diff(); plus=up.where((up>down)&(up>0),0); minus=down.where((down>up)&(down>0),0)
    p=100*plus.ewm(alpha=1/14,adjust=False).mean()/d.atr; m=100*minus.ewm(alpha=1/14,adjust=False).mean()/d.atr
    d['adx']=(100*(p-m).abs()/(p+m).replace(0,np.nan)).ewm(alpha=1/14,adjust=False).mean()
    d['range_high']=h.shift().rolling(100).max(); d['range_low']=l.shift().rolling(100).min()
    return d

def strict_signal(r,higher,sentiment=None,fundamental=None,kind='crypto',tick=None):
    p=float(r.close); a=float(r.atr); side=1 if r.ema20>r.ema50>r.ema100 else -1 if r.ema20<r.ema50<r.ema100 else 0
    gates={'Aligned trend':bool(side and (higher.ema20-higher.ema50)*side>0 and (higher.ema50-higher.ema100)*side>0),'ADX >= 25':bool(r.adx>=25),'RSI controlled':bool(52<=r.rsi<=68 if side==1 else 32<=r.rsi<=48),'MACD aligned':bool(r.macd*side>0),'Breakout':bool(p>r.resistance if side==1 else p<r.support),'Volume >= 1.5x':bool(r.volume_ratio>=1.5),'Volatility acceptable':bool(p>0 and .001<=a/p<=.04),'Not extended':bool(abs(p-r.ema20)<=3*a),'News not opposing':bool(sentiment is None or sentiment*side>=-.1),'Cash equity long only':bool(kind!='stock' or side==1),'Fundamentals not opposing':bool(fundamental is None or fundamental*side>=0)}
    risk=1.5*a; entry=p
    if tick and float(tick)>0 and np.isfinite(risk):
        t=float(tick); entry=round(p/t)*t; risk=np.ceil(risk/t)*t
    stop=entry-side*risk; target=entry+side*3*risk
    gates['Positive price levels']=bool(side and np.isfinite(risk) and risk>0 and min(entry,stop,target)>0)
    # Avoid nearby known barriers; if breakout is beyond the 100-bar extreme there is no known barrier, not proof of upside.
    gates['Room to target']=bool((r.range_high<=entry or r.range_high>=target) if side==1 else (r.range_low>=entry or r.range_low<=target))
    ok=all(gates.values()); return {'direction':('LONG' if side==1 else 'SHORT') if ok else 'WAIT','entry':float(entry) if ok else None,'stop':float(stop) if ok else None,'target':float(target) if ok else None,'risk_reward':3 if ok else None,'score':sum(gates.values()),'votes':gates,'atr':float(a),'rsi':float(r.rsi),'failed':[k for k,v in gates.items() if not v]}
