# NIFTY F&O Algorithmic, Orderflow & Paper Trading Engine

A dedicated, standalone algorithmic trading, orderflow/footprint analytics, backtesting, and paper-execution engine strictly for **NIFTY 50 Spot & NIFTY F&O (`NFO`)** via **Angel SmartAPI (TOTP)**, **WebSocket**, and **HTTP Webhooks**.

---

## Architecture & Core Modules

| Area | Key Files | Purpose |
|---|---|---|
| **Universe & Auth** | `src/nifty_universe.py`, `src/angel_client.py` | Strict `NIFTY` (`99926000`) + `NFO` `NIFTY` options/futures filter; Angel SmartAPI TOTP & browser login with same-day `tokens.json` caching |
| **Execution & Risk** | `src/execution_modes.py`, `src/risk_manager.py`, `src/sl_tp_engine.py`, `src/paper_ledger.py` | 3 execution modes (`PLAIN_OPTION_BUY`, `HEDGED_OPTION_BUY`, `HEDGED_OPTION_SELL`), global/per-algo capital pool guards, 7 SL/TP presets, persistent `portfolio_state.json`, `paper_trades.csv`, `trades.jsonl` |
| **Algorithms** | `src/algorithms/`, `src/strategy_factory.py` | 20 directional algos + 9 orderflow & footprint algos (`top_and_orderflow` selector supported) |
| **Orderflow & Footprint** | `src/orderflow.py`, `src/orderflow_alerts.py` | Real-time & historical tick/volume/delta/OI/footprint bar builder + Telegram alerts (`@nifty_orderflow_signals_bot`) |
| **Live Feed & Webhooks** | `src/data_feed.py`, `src/feed_watchdog.py`, `src/webhook_server.py` | Multi-timeframe (`30s`, `1m`, `3m`, `5m`, `15m`, `30m`, `1h`) WebSocket + webhook server, IST timestamps, `09:15` bootstrap & warmup |
| **Leaderboard & Trades UI** | `src/leaderboard_ui.py`, `src/backtest_board.py`, `src/trades_ui.py`, `src/trades_data.py`, `scripts/pretty_leaderboard.py` | Live HTML/JSON leaderboards (`/leaderboard/top`, `/leaderboard/orderflow`, `/leaderboard/1lakh`, `/leaderboard/backtests`, `/trades`) |
| **Backtester** | `src/backtester.py`, `scripts/run_top10_backtest.py` | Real Angel historical `NFO` option & spot candle backtester (no Black-Scholes fabrication) |
| **Automation & Summaries** | `src/totp_notifier.py`, `src/daily_summary.py`, `install_schedule.sh`, `scripts/install_morning_launchd.sh` | Morning macOS `launchd` wake/TOTP Telegram flow + daily 15:36 IST post-market algo performance & combination summary |

---

## Trading Matrix & Modes

### 1. Execution Modes (`src/execution_modes.py`)
- **`PLAIN_OPTION_BUY`**: Long `CE` (bullish) or Long `PE` (bearish).
- **`HEDGED_OPTION_BUY`**: Bull Call / Bear Put debit spread (buy ATM/ITM leg first, sell OTM leg second).
- **`HEDGED_OPTION_SELL`**: Bull Put / Bear Call credit spread — always places the **protective BUY hedge leg before the SELL short leg** (and exits `SELL` before `BUY`) to minimize NSE SPAN+Exposure margin.

### 2. Capital Modes
- **10-Lakh Full Matrix (`config/default_config.json`, `config/live_matrix.json`, port `5055`)**:
  - Starting balance: `₹10,00,000` (`5%` plain buy / `10%` hedged cap per trade) with global 10-Lakh open-exposure cap across concurrent trades.
- **1-Lakh Orderflow & Top Algos (`config/orderflow_1lakh.json`, port `5056`)**:
  - Starting balance: `₹1,00,000` per algo (`data/paper_trades/matrix_orderflow_1L`), `25%` plain buy / `40%` hedged max per trade, enforcing per-algo `₹1,00,000` capital limits across open trades.

### 3. Timeframes, Strikes, DTE & SL/TP
- **Timeframes:** `1m`, `3m`, `5m`, `15m` (plus `30s`, `30m`, `1h`).
- **Strike Offsets:** `ATM` (nearest 50-pt strike), `OTM` (`CE: spot +30..+130`, `PE: spot -130..-30`), `ITM` (`CE: spot -130..-30`, `PE: spot +30..+130`).
- **DTE Modes:** `INCLUDE_0DTE` (trades weekly expiry including 0-DTE, auto square-off at `15:15`) and `NO_0DTE` (`min_dte=1`, never holds 0-DTE).
- **SL / TP Presets:** `SL10_TP20`, `SL10_TP30`, `FIXED_10X` (`20% / 40%`), `SL20_TP50`, `SL20_TP60`, `FIXED_15X` (`30% / 60%`), `SL50_TP100`.

### 4. Algorithms (`src/algorithms/`)
- **20 Directional Algos:** `supertrend`, `ema_crossover`, `keltner`, `rsi_momentum`, `stochastic`, `bollinger_squeeze`, `macd_trend`, `vwap_intraday`, `donchian`, `orb`, `adx_trend`, `atr_breakout`, `cci`, `golden_cross`, `mean_reversion`, `momentum`, `parabolic_sar`, `price_action`, `ichimoku`, `williams_r`.
- **9 Orderflow & Footprint Algos:** `cvd_divergence`, `orderbook_imbalance`, `delta_surge`, `oi_flow`, `footprint`, `footprint_poc_rejection`, `footprint_absorption`, `cvd_slope`, `flow_exhaustion`.
- Use `--algo top_and_orderflow` to run the 17-algo 1-Lakh orderflow + top-performer suite defined in `config/orderflow_1lakh.json`.

---

## Live Dashboards & Endpoints

All leaderboard views display **IST** timestamps and cross-link across tabs:

| Tab / Endpoint | Port `5057` (Sidecar) | Port `5055` / `5056` (Engine) | Description |
|---|---|---|---|
| **Top Overall** | `/leaderboard/top` | `/leaderboard` | Top 20 strategies across the active matrix |
| **Orderflow Top 20** | `/leaderboard/orderflow` | `/leaderboard/orderflow` | Dedicated Top 20 filtered to Orderflow & Footprint strategies |
| **1 Lakh Mode** | `/leaderboard/1lakh` | `/leaderboard/1lakh` | Dedicated Top 20 for the `₹1,00,000` capital suite (`matrix_orderflow_1L`) |
| **Backtests** | `/leaderboard/backtests?suite=all` | `/leaderboard/backtests?suite=all` | Cross-backtest leaderboard with suite pills: `all`, `of` (BT × Orderflow), `1lakh` (BT × 1 Lakh), `10lakh` (BT × 10 Lakh Full) |
| **Trades Inspector** | `/trades` | `/trades` | Detailed open & closed paper trade inspection |
| **JSON APIs** | `/api/leaderboard/{top,orderflow,1lakh,backtests}` | `/api/leaderboard/...`, `/positions`, `/pnl` | Machine-readable JSON snapshots |

---

## Morning Automation, TOTP & Daily Review

- **Phone TOTP Flow (`--wait-for-totp --notify-totp`)**: Sends a morning Telegram prompt and listens for your 6-digit TOTP before bootstrapping `09:15` live candles (also supports `/totp` mobile web form, WhatsApp/Sinch/Gmail helpers).
- **Orderflow Signal Bot**: Sends real-time orderflow & footprint triggers to Telegram (`@nifty_orderflow_signals_bot`).
- **macOS `launchd` Schedule (`install_schedule.sh`, `com.nifty.fnoengine.plist.template`)**: Automates weekday morning startup and TOTP readiness.
- **Post-Market Daily Summary (`--mode daily-summary`)**: Summarizes each algo's daily performance, market regime (trend vs. chop, timeframe & strike performance), and best complementary algo combinations.

---

## Quick Start

```bash
cp .env.example .env
# Fill Angel SmartAPI & Telegram credentials in .env

# 1. Start the 10-Lakh full matrix live engine (port 5055)
python3 main.py --mode live --wait-for-totp --notify-totp --host 0.0.0.0 \
  --algo all --exec-mode all --strike-offset ATM,OTM,ITM --dte-mode all \
  --interval 1m,3m,5m,15m \
  --sl-tp SL10_TP20,SL10_TP30,FIXED_10X,SL20_TP50,SL20_TP60,FIXED_15X,SL50_TP100

# 2. Start the 1-Lakh Orderflow + Top Algos live engine (port 5056)
python3 main.py --mode live --config config/orderflow_1lakh.json \
  --algo top_and_orderflow --exec-mode all --strike-offset ATM,OTM,ITM \
  --dte-mode all --interval 1m,3m,5m,15m \
  --sl-tp SL10_TP20,SL10_TP30,FIXED_10X,SL20_TP50,SL20_TP60,FIXED_15X,SL50_TP100 \
  --port 5056 --exit-after-close

# 3. Start the standalone Leaderboard sidecar UI (port 5057)
python3 scripts/pretty_leaderboard.py --port 5057

# 4. Run a backtest or daily post-market summary
python3 main.py --mode backtest --csv /path/to/nifty_1m.csv --algo all --exec-mode all --sl-tp all
python3 main.py --mode daily-summary
```

---

## Running Tests

```bash
python3 -m pytest -q
```
