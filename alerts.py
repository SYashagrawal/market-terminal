"""Telegram notifications; no credentials or provider response bodies in logs."""
import os, requests, time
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
        if not send(message):return 'delivery failed'
        c.execute('INSERT INTO alerts VALUES (?,?)',(key,time.time()))
    return 'sent'

def signal(t):
    s=t['signal']; p=s.get('scalp_plan'); extra=('\nMode: '+p['mode']+'\n'+ '\n'.join(f"TP{x['stage']}: {x['price']:.10g} — book {x['fraction']*100:.0f}% of original" for x in p['targets'])+f"\nScaled gross reward/risk: 1:2; estimated net: 1:{s.get('scale_net_reward_risk',0):.2f}") if p else ''; return notify('signal:'+str(t['trade_id']),f"Market Terminal V6.2 | RESEARCH SETUP\n{t['exchange']} {t['symbol']} {s['direction']}\nStrategy: {s.get('strategy','unspecified')}\nTechnical checks: {s.get('technical_score','?')}/10 ({s.get('technical_score_pct','?')}% agreement, NOT win probability)\nHigher timeframe: {s.get('market_trend','unknown')} | {s.get('trend_alignment','unknown')}\nPassed: {', '.join(k for k,v in s.get('technical_checks',{}).items() if v)}\nFailed: {', '.join(k for k,v in s.get('technical_checks',{}).items() if not v) or 'None'}\nSignal ID: {t['trade_id']}\nEntry: {s['entry']:.10g}\nStop: {s['stop']:.10g}\nTarget: {s['target']:.10g}\nGross R:R 1:3 | Estimated net reward/risk: {s.get('net_reward_risk',0):.2f}\nLeverage cap: {3 if t['kind']=='crypto' else 1}x\nRevalidate price before entry. Not an executed order.\n"+'; '.join(t.get('warnings',[]))+extra)
