# Market Terminal
Private multi-asset research dashboard. Not an execution bot or validated profitable strategy.

## Deploy
1. Upload all files to a private GitHub repository (render.yaml must be at root).
2. Get a Twelve Data API key at https://twelvedata.com/ and optionally Alpha Vantage at https://www.alphavantage.co/support/#api-key .
3. On https://dashboard.render.com/ create a Blueprint from your repo. Enter the API keys (leave optional key blank if not using it). Find the generated APP_PASSWORD in Environment.
4. Open the deployed HTTPS URL. Basic authentication accepts any username and the APP_PASSWORD. Do not share your credentials. Free services may sleep; refresh only while the dashboard is open.

## Local
Python 3.11: `python -m venv .venv`, activate it, `pip install -r requirements.txt`. Set environment variables TWELVE_DATA_API_KEY, ALPHA_VANTAGE_API_KEY (optional), APP_PASSWORD. Run `uvicorn main:app --port 8000` and visit http://localhost:8000. Run `python -m unittest test_engine` for offline tests.

## Symbols
BTC/USD, ETH/USD (crypto); AAPL with NASDAQ (stock); RELIANCE with NSE (stock); XAU/USD (gold spot); EUR/USD (forex). Verify exchange, currency, symbol availability and data rights with the provider. NSE/MCX and gold access may require paid subscriptions; XAU/USD is not MCX gold. REST polling is not tick streaming. No broker link, automatic orders, persistent alerts or all-market scan. API caches are process-local; free quotas can be exceeded, especially with auto-refresh. Latest candle discarded conservatively; stale signals suppressed. Daily data timestamps and exchange session calendars are not independently verified.

## Methodology
EMA trend, RSI, MACD histogram, rolling breakout, ATR risk, volume (when available), higher timeframe trend, ticker news sentiment and limited US company fundamentals. Gold macro news is contextual only. Crypto on-chain, gold real yields/USD, Indian company financials and economic calendar are not implemented. Missing optional data is disclosed or absent. Score is a heuristic, never a probability. Entry is last completed candle close, not a guaranteed executable price; short signals may be infeasible. Stop 1.5 ATR, target 3 ATR. Backtest uses technical-only signals, next-bar open entry, conservative stop-first resolution and 10 bps per side. It does not validate the combined live strategy or use point-in-time news/fundamentals. 400 candles is a small sample; no out-of-sample performance claim. Paper trade before considering live execution. No guarantee of accuracy or returns.
