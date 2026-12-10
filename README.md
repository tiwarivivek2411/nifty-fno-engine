# NIFTY F&O Algorithmic & Paper Trading Engine

A dedicated, standalone algorithmic trading & paper-execution engine strictly for **NIFTY 50 Spot & NIFTY F&O (`NFO`)** via **Angel SmartAPI (TOTP)**, **WebSocket**, and **HTTP Webhooks**.

## Key Features

1. **Strict NIFTY-Only F&O Universe (`src/nifty_universe.py`)**
   - Permits only NIFTY Spot (`99926000`) and `NFO` `NIFTY` Futures/Options (`CE`/`PE`/`FUT`).
   - Rejects `BANKNIFTY`, `FINNIFTY`, `MIDCPNIFTY`, equities, and non-NSE/NFO payloads.

2. **TOTP & Publisher Browser Login (`src/angel_client.py`)**
   - Supports the same login conventions as the equity trading repo: `.env` (`ANGEL_*` or `SMART_API_KEY` / `CLIENT_CODE` / `CLIENT_PASSWORD` / `TOTP_SECRET`), `config.json` `credentials` fallback, user-supplied 6-digit TOTP (`--totp 123456` or `--prompt-totp`), `login_via_browser()` (`--login-method browser`), and `tokens.json` same-day caching.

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

6. **Live Multi-Timeframe (`30s`, `1m`, `3m`, `5m`, `15m`) / Webhooks / Month-Long Persistence (`src/webhook_server.py`, `src/paper_ledger.py`)**
   - **Real Option Quotes Only (No Black-Scholes):** Uses live Angel WebSocket option ticks, webhook `option_quotes`, Angel `ltpData`, and real historical `NFO` `getCandleData` candles (if no real option quote is available, the engine skips entry rather than fabricating Black-Scholes prices).
   - **Multi-Timeframe Engine:** Supports `30s`, `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, comma-separated lists (`--interval 30s,1m,3m,5m,15m`), or `--interval all` simultaneously.
   - Starting account balance: **₹10,00,000 (10 Lakh)**; persists across restarts in `portfolio_state.json`, `paper_trades.csv`, and `trades.jsonl` so you can run continuously for a month to find the best algo.
   - Live mode (`--mode live`) defaults to `ONE_MINUTE` candles, pre-subscribes ATM ± 6 option strikes on WebSocket, bootstraps from `09:15` (with prior-day indicator warmup + today replay), and exposes live status & leaderboard endpoints on `http://127.0.0.1:5055`.
   - Endpoints: `POST /webhook/tick`, `POST /webhook/candle`, `POST /webhook/signal`, `POST /square-off`, `GET /positions`, `GET /pnl`, `GET /leaderboard`, `GET /paper-trades`, plus mobile TOTP auth endpoints `GET /totp`, `GET /auth/status`, `POST /auth/totp`, and `GET|POST /webhook/whatsapp`.

7. **Daily Morning Phone TOTP Notification & Remote Submission (`src/totp_notifier.py`)**
   - Supports WhatsApp (CallMeBot outbound, Meta Cloud API 2-way, Twilio WhatsApp 2-way), Telegram Bot (2-way long-polling with zero tunnel/port-forwarding needed), `ntfy.sh` push app, SMTP/Gmail, generic webhooks, and a mobile-friendly `/totp` web form.
   - `--mode live --wait-for-totp --notify-totp` notifies your phone and waits non-blockingly for your 6-digit TOTP before running the `09:15` bootstrap.
   - `scripts/install_morning_launchd.sh` installs a Mon–Fri 09:00 AM macOS `launchd` schedule running `--mode totp-listen --notify-totp`.

## Quick Start

```bash
cp .env.example .env
# Fill ANGEL_* (or SMART_API_KEY, CLIENT_CODE, CLIENT_PASSWORD, TOTP_SECRET) in .env

# List all 10 algos, 3 execution modes, and 10x-20x SL/TP presets
python3 main.py --mode list-algos

# Inspect India hedged option sell margin savings
python3 main.py --mode margin-demo

# Start Webhook Paper Trading Server (1-minute default, all algos & modes)
python3 main.py --mode webhook --algo all --exec-mode all --sl-tp FIXED_15X --interval ONE_MINUTE

# Start Angel Live WebSocket + TOTP Paper Trading from 09:15 (prompts for TOTP if --prompt-totp)
python3 main.py --mode live --prompt-totp --algo all --exec-mode all --sl-tp FIXED_15X --interval ONE_MINUTE

# Or notify your phone & wait for TOTP via Telegram / WhatsApp / mobile /totp page
python3 main.py --mode live --wait-for-totp --notify-totp --host 0.0.0.0 --algo all --exec-mode all --sl-tp FIXED_15X

# Standalone morning TOTP notification + phone listener (and optional macOS 09:00 weekday schedule)
python3 main.py --mode totp-listen --notify-totp --host 0.0.0.0
bash scripts/install_morning_launchd.sh

# Or pass TOTP directly / use browser publisher login
python3 main.py --mode live --totp 123456 --algo supertrend --exec-mode HEDGED_OPTION_SELL --sl-tp FIXED_15X
python3 main.py --mode live --login-method browser --algo all --exec-mode all --sl-tp FIXED_15X

# Run Backtest on local NIFTY CSV across all algos, modes, and SL/TP presets
python3 main.py --mode backtest --csv /path/to/nifty_5m.csv --algo all --exec-mode all --sl-tp all
```

## Running Tests

```bash
python3 -m pytest -v
```
