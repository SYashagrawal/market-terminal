"""Conservative position review; no orders are placed."""
import math

def review(trade, price, bars=None, higher=None, sentiment=None):
    side=1 if trade['direction']=='LONG' else -1
    entry=trade['actual']['entry']; stop=trade['stop']; target=trade['target']; risk=side*(entry-stop)
    def result(action,reasons):
        return dict(action=action,reasons=reasons,price=price,unrealized_R=round(side*(price-entry)/risk,4) if risk>0 else None,stop=stop,target=target)
    if not math.isfinite(price) or price<=0: raise ValueError('Invalid price')
    if risk<=0 or side*(target-entry)<=0:return result('EXIT',['Actual fill is outside original risk boundaries; review immediately'])
    if side*(price-stop)<=0:return result('EXIT',['Original stop reached or breached'])
    if side*(price-target)>=0:return result('EXIT',['Original 3R target reached; no automatic extension'])
    if bars is None or higher is None or len(bars)<2:return result('UNAVAILABLE',['Fresh trend evidence unavailable; original protective orders remain essential'])
    r,p=bars.iloc[-1],bars.iloc[-2]; h=higher.iloc[-1]
    reverse=[(side*(r.close-r.ema20)<0 and side*(p.close-p.ema20)<0,'Two completed closes against EMA20'),(side*r.macd<0 and side*p.macd<0,'Persistent opposing MACD'),(side*(h.ema20-h.ema50)<0,'Higher timeframe reversal'),(side*(r.rsi-50)<-5,'Opposing RSI'),(side*(r.close-(r.support if side==1 else r.resistance))<0,'Adverse structure break')]
    reasons=[msg for yes,msg in reverse if yes]
    if sentiment is not None and sentiment*side<-.2:reasons.append('Opposing asset-specific news sentiment')
    if len(reasons)>=3 or (reverse[-1][0] and reverse[1][0]):return result('EXIT',reasons)
    # Preserve the original V6.1 full-exit criteria above. Moderate adverse
    # evidence can suggest a single partial reduction, never a presumed fill.
    booked=sum(f['fraction'] for f in trade['actual'].get('partials',[]))
    if len(reasons)>=2 and booked<.5 and side*(price-entry)!=0:
        v=result('PARTIAL EXIT',reasons+['Review partial profit booking' if side*(price-entry)>0 else 'Review partial loss reduction'])
        v['suggested_exit_fraction']=min(.5-booked,1-booked)
        return v
    if reasons:return result('WAIT',reasons+['Mixed evidence; do not widen stop'])
    if side*(price-entry)>0 and side*(r.ema20-r.ema50)>0 and side*(h.ema20-h.ema50)>0 and side*r.macd>0 and side*(r.rsi-50)>0:return result('HOLD',['Position profitable; momentum and higher timeframe aligned','Keep original stop and target'])
    return result('WAIT',['No confirmed continuation or reversal; retain original risk limits'])
