"""One scheduled batch, no web server. Private repo only; no order placement."""
import os,json,html,time, pathlib
import main,scanner,journal,alerts

def run():
    mode=os.getenv('JOB_MODE','scan'); errors=[]
    if mode=='test':
        if not alerts.send('Market Terminal V6: Telegram connection test. No trade signal.'):raise SystemExit('Telegram delivery failed; check repository secrets and bot chat')
    elif mode in ('confirm','close'):
        tid=os.getenv('TRADE_ID',''); row=next((r for r in journal.list_rows() if r['id']==tid),None)
        if not row:raise SystemExit('Signal ID not found')
        if mode=='confirm':
            if row.get('actual'):raise SystemExit('Entry already recorded')
            entry=float(os.environ['FILL_PRICE']); exit=None
        else:
            if not row.get('actual') or row['actual']['exit'] is not None:raise SystemExit('No confirmed open position')
            entry=row['actual']['entry'];exit=float(os.environ['FILL_PRICE'])
        import math
        if not all(math.isfinite(x) and x>0 for x in [entry]+([exit] if exit is not None else [])):raise SystemExit('Invalid fill price')
        journal.actual(tid,entry,exit,'Manual workflow entry')
    else:
        for name,fn in [('position review',main.positions_review),('journal refresh',main.refresh)]:
            try:fn()
            except Exception as e:errors.append(name+': '+type(e).__name__)
        kind=os.getenv('AUTO_SCAN_MARKET','crypto'); iv=os.getenv('AUTO_SCAN_INTERVAL','15min')
        if kind not in ('crypto','stock','both') or iv not in ('5min','15min','1h'):raise SystemExit('Invalid scanner settings')
        scanner.run(kind,iv,main.evaluate)
    state=scanner.status(); state['task_errors']=errors;state['generated_at']=time.time();state['mode']=mode
    rows=journal.list_rows(); report={'scan':state,'journal':rows};pathlib.Path('output').mkdir(exist_ok=True)
    pathlib.Path('output/report.json').write_text(json.dumps(report,indent=2,default=str,allow_nan=False))
    # Standalone private report: escaped data, no secret or frontend API calls.
    esc=lambda v:html.escape(str(v)); cards=''.join(f'<div class="card"><h3>{esc(k)}</h3><p>Checked {v.get("checked",0)} / {v.get("deep_scan_planned",0)} · Failed {v.get("failed",0)}</p><p>Catalog {v.get("catalog",0)} · Liquid {v.get("liquid",0)}</p></div>' for k,v in state.get('progress',{}).items())
    results=''.join(f'<div class="card"><h2>{esc(t["symbol"])} — {esc(t["signal"]["direction"])}</h2><p>{esc(t["signal"].get("strategy"))} · ID {esc(t["trade_id"])}</p><p>Entry {esc(t["signal"]["entry"])} · Stop {esc(t["signal"]["stop"])} · Target {esc(t["signal"]["target"])}</p></div>' for t in state.get('results',[]))
    body=f'<h1>Market Terminal V6</h1><p>Private scheduled research report · {esc(time.strftime("%Y-%m-%d %H:%M UTC",time.gmtime()))}</p>{cards}{results or "<p>No new published signal in this run. Check diagnostics and coverage.</p>"}<h2>Diagnostics</h2><pre>{esc(json.dumps(state,indent=2,default=str))}</pre><h2>Journal / actual execution</h2><pre>{esc(json.dumps(rows,indent=2,default=str))}</pre>'
    pathlib.Path('output/index.html').write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Market Terminal V6</title><style>body{background:#101619;color:#e8eeee;font:16px system-ui;max-width:1000px;margin:auto;padding:24px} .card,pre{background:#182327;padding:18px;border:1px solid #34454a;border-radius:12px;white-space:pre-wrap;overflow-wrap:anywhere}h1,h2{color:#b0e9d7}</style>'+body)
    print('Batch complete; see private report artifact. State:',state.get('state'),'Errors:',len(errors)+len(state.get('errors',[])))
if __name__=='__main__':run()
