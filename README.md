# NIFTY F&O Algorithmic & Paper Trading Engine

A dedicated, standalone algorithmic trading & paper-execution engine strictly for **NIFTY 50 Spot & NIFTY F&O (`NFO`)** via **Angel SmartAPI (TOTP)**, **WebSocket**, and **HTTP Webhooks**.

## Key Features

1. **Strict NIFTY-Only F&O Universe (`src/nifty_universe.py`)**
   - Permits only NIFTY Spot (`99926000`) and `NFO` `NIFTY` Futures/Options (`CE`/`PE`/`FUT`).
   - Rejects `BANKNIFTY`, `FINNIFTY`, `MIDCPNIFTY`, equities, and non-NSE/NFO payloads.

2. **TOTP Authentication (`src/angel_client.py`)**
   - Supports user-supplied 6-digit TOTP (`--totp 123456` or interactive prompt), `ANGEL_TOTP_SECRET` via `pyotp`, and `tokens.json` caching.

3. **3 NIFTY F&O Execution Modes (`src/execution_modes.py`)**
   - `PLAIN_OPTION_BUY`: Long CE (bullish) or Long PE (bearish) — **strictly max 5% of account value** (`₹50,000` on ₹10 Lakh).
   - `HEDGED_OPTION_BUY`: Bull Call / Bear Put debit spread (buy ATM/ITM leg first, sell OTM leg second) — **max 10% of account value** (`₹1,00,000` on ₹10 Lakh).
   - `HEDGED_OPTION_SELL`: Bull Put / Bear Call credit spread — **always places the protective BUY hedge leg BEFORE the SELL short leg** (and squares off SELL leg before BUY leg on exit) so India NSE SPAN+Exposure margin collapses from ~₹1.5L+/lot to spread margin (~₹20k–₹35k/lot), capped at **10% of account value**.

4. **10 Directional Algorithms (`src/algorithms/`)**
   - `supertrend`, `ema_crossover`, `keltner`, `rsi_momentum`, `stochastic`, `bollinger_squeeze`, `macd_trend`, `vwap_intraday`, `donchian`, `orb`.

5. **6 SL/TP Modes at 10x–20x Equity Baseline (`src/sl_tp_engine.py`)**
   - Scaled 10x–20x from the 2% equity intraday baseline (`20%–40%` SL, `40%–80%` TP):
   - `FIXED_PCT` (`FIXED_10X`, `FIXED_15X`, `FIXED_20X`)
   - `TRAILING_SL` (`TRAILING_10X`, `TRAILING_15X`)
   - `BREAKEVEN_TRAIL` (`BREAKEVEN_15X`)
   - `STEP_TRAIL` (`STEP_TRAIL_20X`)
   - `ATR_DYNAMIC` (`ATR_DYNAMIC_15X`)
   - `NONE_SIGNAL_ONLY` (`SIGNAL_ONLY`)

6. **Live Webhooks + Angel WebSocket + Paper Trade Ledger (`src/webhook_server.py`, `src/paper_ledger.py`)**
   - Starting account balance: **₹10,00,000 (10 Lakh)**.
   - Every trade entry/exit is logged to `data/paper_trades/paper_trades.csv`, `trades.jsonl`, and `portfolio_state.json` to confirm realized/unrealized P&L.
   - Webhook endpoints: `POST /webhook/tick`, `POST /webhook/candle`, `POST /webhook/signal`, `POST /square-off`, `GET /positions`, `GET /pnl`, `GET /paper-trades`.

## Quick Start

```bash
cp .env.example .env
# Fill ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PASSWORD (leave ANGEL_TOTP_SECRET blank if entering TOTP manually)

# List all 10 algos, 3 execution modes, and 10x-20x SL/TP presets
python3 main.py --mode list-algos

# Inspect India hedged option sell margin savings
python3 main.py --mode margin-demo

# Start Webhook Paper Trading Server (receives live NIFTY F&O ticks/candles/signals)
python3 main.py --mode webhook --algo supertrend --exec-mode HEDGED_OPTION_SELL --sl-tp FIXED_15X

# Start Angel Live WebSocket + TOTP Paper Trading
python3 main.py --mode live --totp 123456 --algo keltner --exec-mode HEDGED_OPTION_BUY --sl-tp TRAILING_15X

# Run Backtest on local NIFTY CSV across all algos & modes
python3 main.py --mode backtest --csv /path/to/nifty_5m.csv --algo all --exec-mode all --sl-tp FIXED_15X
```

## Running Tests

```bash
python3 -m pytest -v
```
