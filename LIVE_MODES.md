# NIFTY F&O Live & Backtest Modes Reference

This document summarizes the active testing matrix configured in [config/default_config.json](config/default_config.json) and [config/live_matrix.json](config/live_matrix.json) for both live Angel SmartAPI paper trading and real-data backtesting.

## 1. Account & Capital Allocation Rules
- **Universe:** Strictly `NIFTY` Spot (`99926000`) and `NFO` `NIFTY` Options/Futures (real Angel quotes only, no Black-Scholes).
- **Starting Account Balance:** `₹10,00,000` (10 Lakh)
- **Plain Option Buy (`PLAIN_OPTION_BUY`):** Max `5%` of account value (`₹50,000`) per trade.
- **Hedged Option Buy (`HEDGED_OPTION_BUY`):** Max `10%` of account value (`₹1,00,000`) per trade (Bull Call / Bear Put debit spread).
- **Hedged Option Sell (`HEDGED_OPTION_SELL`):** Max `10%` of account value (`₹1,00,000`) per trade. Always executes the **protective BUY hedge leg first**, then the **SELL short leg second** (and squares off `SELL` before `BUY` on exit) to reduce India F&O SPAN+Exposure margin.

## 2. Timeframes (All 4)
- `1m` (`ONE_MINUTE`)
- `3m` (`THREE_MINUTE`)
- `5m` (`FIVE_MINUTE`)
- `15m` (`FIFTEEN_MINUTE`)

*(Also supports `30s`, `30m`, `1h`.)*

## 3. Strike Selection Modes (All 3)
- **`ATM`**: Nearest `50`-point strike to spot.
- **`OTM`**:
  - `CE`: strike in `[spot + 30, spot + 130]`
  - `PE`: strike in `[spot - 130, spot - 30]`
- **`ITM`**:
  - `CE`: strike in `[spot - 130, spot - 30]`
  - `PE`: strike in `[spot + 30, spot + 130]`

## 4. DTE Expiry Modes (Both)
- **`INCLUDE_0DTE`**: Trades the nearest weekly expiry including `0-DTE` on expiry day (auto square-off at `15:15`).
- **`NO_0DTE`**: Always selects contracts with `min_dte=1` (rolls to next week's expiry on expiry day and never holds `0-DTE` positions).

## 5. SL / TP Modes (All 7)
| Preset Name | Stop Loss | Take Profit |
|---|---:|---:|
| `SL10_TP20` | 10% | 20% |
| `SL10_TP30` | 10% | 30% |
| `FIXED_10X` | 20% | 40% |
| `SL20_TP50` | 20% | 50% |
| `SL20_TP60` | 20% | 60% |
| `FIXED_15X` | 30% | 60% |
| `SL50_TP100` | 50% | 100% |

## 6. All 20 Directional Algorithms
`supertrend`, `ema_crossover`, `keltner`, `rsi_momentum`, `stochastic`, `bollinger_squeeze`, `macd_trend`, `vwap_intraday`, `donchian`, `orb`, `adx_trend`, `atr_breakout`, `cci`, `golden_cross`, `mean_reversion`, `momentum`, `parabolic_sar`, `price_action`, `ichimoku`, `williams_r`.

## 7. Ready-to-Run Live & Backtest Commands

```bash
# Live paper trading with Telegram TOTP + 09:15 bootstrap across all 4 timeframes, 3 strike modes, 20 algos, 3 exec modes, 7 SL/TPs:
python3 main.py --mode live --wait-for-totp --notify-totp --host 0.0.0.0 \
  --algo all --exec-mode all --strike-offset ATM,OTM,ITM --dte-mode all \
  --interval 1m,3m,5m,15m \
  --sl-tp SL10_TP20,SL10_TP30,FIXED_10X,SL20_TP50,SL20_TP60,FIXED_15X,SL50_TP100

# Live leaderboard endpoint while running:
curl -s http://127.0.0.1:5055/leaderboard
```
