"""Telegram notifications; no credentials or provider response bodies in logs."""
import os, requests, time, hashlib
import journal

def configured():
    return bool(os.getenv('TELEGRAM_BOT_TOKEN') and os.getenv('TELEGRAM_CHAT_ID'))

def send(message):
    if not configured(): return False
    try:
        r=requests.post('https://api.telegram.org/bot'+os.environ['TELEGRAM_BOT_TOKEN']+'/sendMessage',json={'chat_id':os.environ['TELEGRAM_CHAT_ID'],'text':message[:4000]},timeout=12)
        return r.ok and r.json().get('ok') is True
    except (requests.RequestException,ValueError): return False

def notify(key,message):
    if not configured():return 'not configured'
    with journal.db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, sent REAL)')
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM alerts WHERE id=?',(key,)).fetchone():return 'already sent'
        c.execute('INSERT INTO alerts VALUES (?,?)',(key,time.time()))
    if not send(message):
        with journal.db() as c:c.execute('DELETE FROM alerts WHERE id=?',(key,))
        return 'delivery failed'
    return 'sent'

def signal(t):
    s=t['signal']
    key='signal:'+str(t['trade_id'])
    if t.get('kind')=='crypto':
        r=s.get('research',{});wp=r.get('win_probability') or {};pct=wp.get('raw_pct',wp.get('pct'))
        if r.get('category')!='ENTRY READY' or s.get('technical_score',0)<7 or wp.get('sample',0)<20 or pct is None or not float(pct)>60:return 'watchlist only'
        key='ready:'+hashlib.sha256(f"{t['exchange']}:{t['symbol']}:{s['direction']}:{t.get('entry_interval')}:{t.get('as_of')}".encode()).hexdigest()[:24]
    return notify(key,f"Market Terminal V6 | RESEARCH SETUP\n{t['exchange']} {t['symbol']} {s['direction']}\nStrategy: {s.get('strategy','unspecified')}\nTechnical checks: {s.get('technical_score','?')}/10 ({s.get('technical_score_pct','?')}% agreement, NOT win probability)\nHigher timeframe: {s.get('market_trend','unknown')} | {s.get('trend_alignment','unknown')}\nPassed: {', '.join(k for k,v in s.get('technical_checks',{}).items() if v)}\nFailed: {', '.join(k for k,v in s.get('technical_checks',{}).items() if not v) or 'None'}\nSignal ID: {t['trade_id']}\nEntry: {s['entry']:.10g}\nStop: {s['stop']:.10g}\nTarget: {s['target']:.10g}\nGross R:R 1:3 | Estimated net reward/risk: {s.get('net_reward_risk',0):.2f}\nLeverage cap: {3 if t['kind']=='crypto' else 1}x\nRevalidate price before entry. Not an executed order.\n"+'; '.join(t.get('warnings',[]))+research_text(s))


def research_text(s):
    r=s.get('research',{})
    wp=r.get('win_probability') or {}; pct=wp.get('pct'); estimate=f'{pct}% ({wp.get("sample")} comparable resolved signals; uncalibrated)' if pct is not None else f'Not enough data ({wp.get("sample",0)}/20 comparable resolved signals)'
    return (f"\nQuality: {r.get('quality_score','Unavailable')}/100 (heuristic) | Timing: {r.get('entry_timing','Unavailable')}\nPattern: {r.get('pattern_summary','Unavailable')}\nVolatility: {r.get('volatility')} | 5m ATR: {r.get('atr5_pct')}% | 15m ATR: {r.get('atr15_pct')}%\nBTC: {r.get('btc_trend')} | Entry status: {r.get('category')}\nRecommendation: {r.get('recommendation','Review manually')}\nEstimated win probability: {estimate} ({wp.get('method','Historical comparison')})" if r else '')
