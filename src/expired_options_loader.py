"""Load expired NSE NIFTY weekly/monthly 1-minute option datasets into QuoteProvider & NiftyUniverse."""

import json
import os
from typing import Dict, List, Optional
import urllib.parse
import urllib.request

import pandas as pd

from .execution_modes import QuoteProvider
from .models import OptionContract
from .nifty_universe import NiftyUniverse


def load_expired_options_csv(
    csv_path: str,
    universe: NiftyUniverse,
    quote_provider: QuoteProvider,
    lot_size: int = 75,
) -> int:
    """
    Load an external 1-minute expired NIFTY options CSV (e.g., Kaggle/Breeze/Upstox export)
    into `universe` and `quote_provider` for zero-lookahead multi-month backtesting.

    Supported columns:
      - timestamp (or datetime / date)
      - close (or ltp)
      - symbol (or tradingsymbol), OR (expiry + strike + option_type/right)
    """
    df = pd.read_parquet(csv_path) if str(csv_path).lower().endswith(".parquet") else pd.read_csv(csv_path)
    if df.empty:
        return 0

    cols = {c.lower().strip(): c for c in df.columns}
    ts_col = cols.get("timestamp") or cols.get("datetime") or cols.get("date")
    px_col = cols.get("close") or cols.get("ltp")
    sym_col = cols.get("symbol") or cols.get("tradingsymbol")
    exp_col = cols.get("expiry") or cols.get("expiry_date")
    strike_col = cols.get("strike") or cols.get("strike_price")
    right_col = cols.get("option_type") or cols.get("right")

    if not ts_col or not px_col:
        raise ValueError(f"CSV {csv_path} must contain timestamp and close/ltp columns.")

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work[ts_col]).dt.strftime("%Y-%m-%d %H:%M:%S")
    work["close"] = work[px_col].astype(float)

    use_explicit_sym = bool(sym_col) and not (
        exp_col and strike_col and right_col and (work[sym_col].astype(str).str.strip().str.upper() == "NIFTY").all()
    )
    if use_explicit_sym:
        work["_sym"] = work[sym_col].astype(str).str.strip().str.upper()
    elif exp_col and strike_col and right_col:
        exp_codes = pd.to_datetime(work[exp_col]).dt.strftime("%d%b%y").str.upper()
        opts = work[right_col].astype(str).str.strip().str.upper().map(lambda x: "CE" if x in ("CE", "CALL", "C") else "PE")
        strikes = work[strike_col].astype(float).round().astype(int).astype(str)
        work["_sym"] = "NIFTY" + exp_codes + strikes + opts
    else:
        raise ValueError("Dataset must provide full contract 'symbol' or ('expiry', 'strike', 'option_type').")

    loaded = 0
    for sym, sub in work.groupby("_sym"):
        if sym not in universe.contracts and exp_col and strike_col and right_col:
            first = sub.iloc[0]
            opt = "CE" if str(first[right_col]).strip().upper() in ("CE", "CALL", "C") else "PE"
            exp_str = pd.to_datetime(first[exp_col]).strftime("%d%b%Y").upper()
            st = float(first[strike_col])
            oc = OptionContract(
                symbol=sym,
                token=f"EXP_{sym}",
                expiry=exp_str,
                strike=st,
                option_type=opt,
                lot_size=lot_size,
                exchange="NFO",
            )
            universe.contracts[sym] = oc
            universe.by_token[oc.token] = oc
            if exp_str not in universe.expiries:
                universe.expiries.append(exp_str)

        loaded += quote_provider.load_option_candles(sym, "", sub[["timestamp", "close"]])
    return loaded


def fetch_upstox_expired_expiries(access_token: str, instrument_key: str = "NSE_INDEX|Nifty 50") -> List[str]:
    """Fetch available historical expired NIFTY expiry dates from Upstox Plus API."""
    q = urllib.parse.urlencode({"instrument_key": instrument_key})
    req = urllib.request.Request(
        f"https://api.upstox.com/v2/expired-instruments/expiries?{q}",
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return list(data.get("data") or [])


def fetch_upstox_expired_candles(
    access_token: str,
    expired_instrument_key: str,
    interval: str = "1minute",
    to_date: str = "2026-12-24",
    from_date: str = "2026-07-01",
) -> pd.DataFrame:
    """Fetch 1-minute OHLC+OI candles for an expired option from Upstox Plus API."""
    ekey = urllib.parse.quote(expired_instrument_key, safe="")
    url = f"https://api.upstox.com/v2/expired-instruments/historical-candle/{ekey}/{interval}/{to_date}/{from_date}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    candles = (data.get("data") or {}).get("candles") or []
    if not candles:
        return pd.DataFrame()
    # Upstox returns [ts, open, high, low, close, volume, oi]
    df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"][: len(candles[0])])
    df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    return df.sort_values("timestamp").reset_index(drop=True)
