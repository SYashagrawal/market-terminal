"""Optional, experimental crypto research. No qualification decisions or probability claims."""
import math,time,threading
from concurrent.futures import ThreadPoolExecutor
from strategy import features

_pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='optional-research')
_lock=threading.Lock(); _cache={}; _pending=set()
_ticker_context={};_oi_previous={};_breadth={}
def ingest_tickers(quotes, symbols):
    now=time.time(); changes={}
    with _lock:
        for sym in symbols:
            q=quotes.get(sym,{})
            try:
                close=float(q['close']); op=float(q['open'])
                if not (math.isfinite(close) and math.isfinite(op) and min(close,op)>0):continue
                changes[sym]=100*(close/op-1)
            except (KeyError,ValueError,TypeError):pass
        global _breadth
        _breadth={'at':now,'sample':len(changes),'positive_pct':round(100*sum(x>0 for x in changes.values())/len(changes),1) if changes else None}
        for sym in symbols:
            q=quotes.get(sym,{}); c={'at':now,'relative_btc_change_pct':round(changes[sym]-changes['BTCUSD'],3) if sym in changes and 'BTCUSD' in changes else None}
            try:
                oi=float(q['oi']);prev=_oi_previous.get(sym)
                if math.isfinite(oi) and oi>0:
                    if prev and 30<=now-prev[0]<=900 and prev[1]>0:c.update(oi_change_pct=round(100*(oi/prev[1]-1),3),oi_elapsed_sec=round(now-prev[0]))
                    if not prev or now-prev[0]>=30:_oi_previous[sym]=(now,oi)
            except (KeyError,TypeError,ValueError):pass
            _ticker_context[sym]=c

def ticker_context(symbol):
    with _lock:
        c=dict(_ticker_context.get(symbol,{}));b=dict(_breadth)
    if time.time()-c.get('at',0)>180:return {}
    if b.get('positive_pct') is not None:c['breadth']=f"{b['positive_pct']}% positive ({b['sample']} catalog tickers; exchange open-to-close field)"
    return c

def cached_micro(symbol,exchange):
    with _lock:
        old=_cache.get((symbol,exchange,'1min'))
        return bool(old and 60<=time.time()-old[1].datetime.iloc[-1].timestamp()<=132)

def optional_frames(symbol,exchange,fetch,intervals=('1min','4h')):
    """Nonblocking bounded prefetch; cached completed candles only."""
    out={}
    def load(key):
        sym,ex,iv=key
        try:
            d,_=fetch('crypto',sym,ex,iv)
            secs={'1min':60,'4h':14400,'5min':300,'15min':900,'1h':3600,'1day':86400}[iv]
            if not secs<=time.time()-d.datetime.iloc[-1].timestamp()<=2.2*secs:return
            with _lock:
                if len(_cache)>=128:_cache.pop(next(iter(_cache)))
                _cache[key]=(time.time(),d)
        except Exception:pass
        finally:
            with _lock:_pending.discard(key)
    with _lock:
        for iv in intervals:
            key=(symbol,exchange,iv); old=_cache.get(key); ttl={'1min':60,'4h':900,'5min':180,'15min':180,'1h':600,'1day':3600}[iv];secs={'1min':60,'4h':14400,'5min':300,'15min':900,'1h':3600,'1day':86400}[iv]
            if old and time.time()-old[0]<=ttl and secs<=time.time()-old[1].datetime.iloc[-1].timestamp()<=2.2*secs:out[iv]=old[1];continue
            if key not in _pending and len(_pending)<4:
                _pending.add(key)
                try:_pool.submit(load,key)
                except Exception:_pending.discard(key)
    return out

def entry_plan(s,q,tick,reference):
    """Anchor plan to live bid/ask after baseline direction selection; never call a chased entry ready."""
    side=1 if s['direction']=='LONG' else -1
    price=float(q['ask' if side==1 else 'bid']); ref=float(reference); atr=float(s['atr'])
    tick=float(tick or 0); risk=.005*price
    if tick>0:
        price=(math.ceil(price/tick-1e-9) if side==1 else math.floor(price/tick+1e-9))*tick
        risk=math.ceil(.005*price/tick-1e-9)*tick
    stop=price-side*risk;target=price+side*3*risk
    if not all(math.isfinite(v) and v>0 for v in (price,risk,stop,target)):raise ValueError('Invalid executable levels')
    drift=side*(price-ref)/ref*100;spread=(float(q['ask'])-float(q['bid']))/((float(q['ask'])+float(q['bid']))/2)*100
    s.update(entry=price,stop=stop,target=target,risk_reward=3,entry_reference=ref,entry_drift_pct=round(drift,4),entry_spread_pct=round(spread,4),entry_quote_at=float(q['timestamp']),entry_moved=abs(price-ref)>.0025*ref or abs(price-ref)>.75*atr)

def patterns(d):
    if d is None or len(d)<30:return [],None
    f=features(d); a=f.iloc[-1]; b=f.iloc[-2]; atr=float(a.atr); p=float(a.close)
    if not math.isfinite(atr) or atr<=0:return [],None
    found=[]
    def add(name,side,state):found.append(dict(name=name,direction=side,state=state))
    body=abs(a.close-a.open); rng=a.high-a.low
    if a.close>a.open and b.close<b.open and a.open<=b.close and a.close>=b.open:add('Bullish engulfing','LONG','Confirmed candle')
    if a.close<a.open and b.close>b.open and a.open>=b.close and a.close<=b.open:add('Bearish engulfing','SHORT','Confirmed candle')
    if rng>0 and min(a.open,a.close)-a.low>2*max(body,.05*atr) and a.high-max(a.open,a.close)<.25*rng:add('Lower wick rejection','LONG','Developing')
    if rng>0 and a.high-max(a.open,a.close)>2*max(body,.05*atr) and min(a.open,a.close)-a.low<.25*rng:add('Upper wick rejection','SHORT','Developing')
    x=f.tail(60).reset_index(drop=True); highs=[];lows=[]
    for i in range(2,len(x)-2):
        if x.high.iloc[i]>=x.high.iloc[i-2:i+3].max():highs.append((i,float(x.high.iloc[i])))
        if x.low.iloc[i]<=x.low.iloc[i-2:i+3].min():lows.append((i,float(x.low.iloc[i])))
    for piv,side,name in ((highs,'SHORT','Double top'),(lows,'LONG','Double bottom')):
        if len(piv)>=2:
            (i,u),(j,v)=piv[-2:]; neck=float(x.low.iloc[i:j+1].min() if side=='SHORT' else x.high.iloc[i:j+1].max())
            if j-i>=4 and abs(u-v)<=.6*atr and abs(neck-u)>=atr:add(name,side,'Confirmed' if (p<neck if side=='SHORT' else p>neck) else 'Developing')
        if len(piv)>=3:
            (i,u),(j,v),(k,w)=piv[-3:]; short=side=='SHORT'; neck=float(x.low.iloc[i:k+1].min() if short else x.high.iloc[i:k+1].max())
            if abs(u-w)<=atr and ((v>max(u,w)+.5*atr) if short else (v<min(u,w)-.5*atr)):add('Head and shoulders' if short else 'Inverse head and shoulders',side,'Confirmed' if (p<neck if short else p>neck) else 'Developing')
    if len(highs)>=2 and len(lows)>=2:
        dh=highs[-1][1]-highs[-2][1];dl=lows[-1][1]-lows[-2][1]
        if abs(dh)<.5*atr and dl>.5*atr:add('Ascending triangle','LONG','Developing')
        elif abs(dl)<.5*atr and dh<-.5*atr:add('Descending triangle','SHORT','Developing')
        elif dh<-.5*atr and dl>.5*atr:add('Symmetrical triangle','NEUTRAL','Developing')
        if dh>0 and dl>0 and dh<dl:add('Rising wedge','SHORT','Developing')
        if dh<0 and dl<0 and dh<dl:add('Falling wedge','LONG','Developing')
        for piv,side in ((highs,'SHORT'),(lows,'LONG')):
            i,u=piv[-2];j,v=piv[-1]; r1=float(x.rsi.iloc[i]);r2=float(x.rsi.iloc[j]);
            if (v>u and r2<r1-3) if side=='SHORT' else (v<u and r2>r1+3):add('RSI divergence',side,'Developing')
    prior=x.iloc[-21:-1]; hi=float(prior.high.max());lo=float(prior.low.min())
    if a.high>hi and p<hi:add('Failed upside breakout / liquidity sweep','SHORT','Confirmed candle')
    if a.low<lo and p>lo:add('Failed downside breakout / liquidity sweep','LONG','Confirmed candle')
    impulse=float(x.close.iloc[-8]-x.close.iloc[-20]); retrace=float(x.close.iloc[-1]-x.close.iloc[-8]);
    if impulse>3*atr and -abs(impulse)*.6<retrace<0:add('Bullish flag candidate','LONG','Developing')
    if impulse<-3*atr and 0<retrace<abs(impulse)*.6:add('Bearish flag candidate','SHORT','Developing')
    return found,a

def enrich(s,d5,d15,hi,q,frames,symbol=None):
    r=s.setdefault('research',{});r['model_version']='short_duration_v2'; warnings=r.setdefault('warnings',[]); side=s['direction']; sign=1 if side=='LONG' else -1
    f=d15 if d15 is not None else d5; pats,a=patterns(f); fast,b=patterns(d5); micro,m=patterns(frames.get('1min')); _,major=patterns(frames.get('4h'))
    r['patterns']=[{**x,'timeframe':'15min' if d15 is not None else '5min'} for x in pats]+[{**x,'timeframe':'5min'} for x in fast]+[{**x,'timeframe':'1min'} for x in micro]
    aligned=any(x['direction']==side for x in pats+fast+micro); opposed=any(x['direction'] not in (side,'NEUTRAL') for x in pats+fast+micro)
    r['pattern_summary']=next((x['name']+' — '+x['state'] for x in r['patterns'] if x['direction']==side),'No aligned pattern detected')
    checks=s.get('technical_checks',{}); moved=s.get('entry_moved',False); r['entry_timing']='Late / moved' if moved or not checks.get('Not extended') else 'Potential early' if m is not None and sign*(m.macd-m.prev_macd)>0 and checks.get('Strategy trigger') else 'Normal / unconfirmed'
    r['reference_candle_price']=s.get('entry_reference');r['live_entry_reference']=s.get('entry');r['entry_deviation_pct']=s.get('entry_drift_pct');r['spread_pct']=s.get('entry_spread_pct');r['entry_quote_at']=s.get('entry_quote_at');r['open_interest']=str(q.get('open_interest')) if q.get('open_interest') is not None else 'Unavailable';r['funding_rate']=str(q.get('funding_rate')) if q.get('funding_rate') is not None else 'Unavailable'
    r['momentum']='Strengthening' if b is not None and sign*(b.macd-b.prev_macd)>0 else 'Weakening / unavailable';r['market_regime']='Unstable' if r.get('volatility') in ('Very high','Extreme') else 'Trending' if s.get('regime')=='TRENDING' else 'Mixed / range possible';r['major_trend']='Unavailable' if major is None else 'Bullish' if major.ema20>major.ema50 else 'Bearish'
    _,daily=patterns(frames.get('1day'));_,hour=patterns(frames.get('1h'))
    r['daily_trend']='Unavailable' if daily is None else 'Bullish' if daily.ema20>daily.ema50 else 'Bearish'
    r['hour_trend']='Unavailable' if hour is None else 'Bullish' if hour.ema20>hour.ema50 else 'Bearish'
    r['target_reachability']='Unavailable'
    if d5 is not None and len(d5)>=36:
        # Descriptive recent 30-minute range, not a duration forecast.
        ranges=(d5.high.rolling(6).max()-d5.low.rolling(6).min())/d5.close.shift(5)*100
        rr=ranges.dropna().tail(48); target_pct=100*abs(s['target']-s['entry'])/s['entry']
        if len(rr):
            r['recent_30m_range_pct']=round(float(rr.median()),3);r['target_reachability']='Target exceeds recent median 30m range' if target_pct>rr.median() else 'Target within recent median 30m range (not directional forecast)'
    r['micro_status']='Completed 1m candles' if m is not None else 'Pending / unavailable';r['order_book_imbalance']='Unavailable';tc=ticker_context(symbol);r['market_breadth']=tc.get('breadth','Unavailable');r['open_interest_change']=f"{tc['oi_change_pct']}% over {tc['oi_elapsed_sec']}s" if 'oi_change_pct' in tc else 'Unavailable';r['relative_strength_btc_pct']=tc.get('relative_btc_change_pct')
    if a is not None:
        struct=float(a.range_low)-.1*float(a.atr) if sign==1 else float(a.range_high)+.1*float(a.atr);dist=sign*(s['entry']-struct);r['structure_stop_pct']=round(100*dist/s['entry'],3) if dist>0 else None
        barrier=float(a.range_high if sign==1 else a.range_low); room=sign*(barrier-s['entry']);r['structure_room_pct']=round(100*room/s['entry'],3) if room>0 else None
        if 0<room<abs(s['target']-s['entry']):warnings.append('Nearby market structure may obstruct the refreshed target')
        if dist>abs(s['entry']-s['stop']):warnings.append('Structure-based stop distance exceeds fixed stop')
        r['market_structure']='Mixed / unconfirmed'; swings=f.tail(60).reset_index(drop=True); ph=[];pl=[]
        for i in range(2,len(swings)-2):
            if swings.high.iloc[i]>swings.high.iloc[i-2:i].max() and swings.high.iloc[i]>=swings.high.iloc[i+1:i+3].max():ph.append(float(swings.high.iloc[i]))
            if swings.low.iloc[i]<swings.low.iloc[i-2:i].min() and swings.low.iloc[i]<=swings.low.iloc[i+1:i+3].min():pl.append(float(swings.low.iloc[i]))
        if len(ph)>=2 and len(pl)>=2:
            if ph[-1]>ph[-2] and pl[-1]>pl[-2]:r['market_structure']='Bullish — higher highs/lows'
            elif ph[-1]<ph[-2] and pl[-1]<pl[-2]:r['market_structure']='Bearish — lower highs/lows'
            r['swing_high']=ph[-1];r['swing_low']=pl[-1];r['structure_break']='Upside' if float(a.close)>ph[-1] else 'Downside' if float(a.close)<pl[-1] else 'No break'
        
        # Retest reference is a research level, not a guaranteed executable fill.
        ref=float(a.ema20); radius=.25*float(a.atr); r['retest_zone_low']=round(max(0,ref-radius),10);r['retest_zone_high']=round(ref+radius,10);
        r['market_structure_basis']='Confirmed local swing pivots and rolling price barriers'; r['relative_volume']=round(float(a.volume_ratio),3) if math.isfinite(float(a.volume_ratio)) else None
        r['bb_width_pct']=round(100*float(a.bb_width),4) if math.isfinite(float(a.bb_width)) else None
        r['volatility_expansion']=bool(a.bb_width>a.prev_width) if math.isfinite(float(a.bb_width)) and math.isfinite(float(a.prev_width)) else None
        if f is not None:
            tail=f.tail(20);v=tail.volume.sum();r['vwap20']=round(float((((tail.high+tail.low+tail.close)/3)*tail.volume).sum()/v),10) if v>0 and math.isfinite(float(v)) else None
    weights={'Market structure':(15,None if not r.get('market_structure') or r['market_structure'].startswith('Mixed') else r['market_structure'].startswith('Bullish' if sign==1 else 'Bearish')),'Entry location':(15,not moved and checks.get('Not extended') and checks.get('Room to target')),'Chart patterns':(15,aligned and not opposed if f is not None else None),'Trend':(10,checks.get('Higher timeframe aligned')),'Momentum':(10,checks.get('Momentum aligned or improving')),'Volume':(10,checks.get('Relative volume >= 0.9')),'Volatility':(10,None if r.get('atr_stop_ratio') is None else r['atr_stop_ratio']<=1),'Candlestick':(5,checks.get('Directional candle')),'BTC context':(5,None if r.get('btc_trend') in (None,'Unavailable') else r['btc_trend']==('Bullish' if sign==1 else 'Bearish')),'Execution':(5,all(s.get('votes',{}).get(k,False) for k in ('Trading friction within risk limit','Funding not excessively adverse')) and r.get('spread_pct',100)<=.15)}
    available=sum(w for w,v in weights.values() if v is not None);r['quality_score']=round(100*sum(w for w,v in weights.values() if v is not None and bool(v))/available) if available else None;r['quality_coverage']=available;r['quality_method']='Experimental heuristic; not win probability'
    if moved:warnings.append('Price moved from analysed candle — live levels recalculated; possible late entry')
    if r.get('spread_pct',0)>.15:warnings.append('Wide bid/ask spread')
    if opposed:warnings.append('Conflicting chart patterns detected')
    for k,v in s.get('votes',{}).items():
        if not v and k not in checks:warnings.append('Advisory: '+k)
    if moved or r.get('spread_pct',0)>.15 or any(not s.get('votes',{}).get(k,True) for k in ('Trading friction within risk limit','Funding not excessively adverse','News not opposing','Volatility within broad safety range')):
        r['category']='PREPARE ENTRY';r['recommendation']='Not recommended for immediate entry — qualified for review'
    r['warnings']=list(dict.fromkeys(warnings))
