import json
import math
import os
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import requests

from .models import OptionContract

NIFTY_SPOT_TOKEN = "99926000"
ANGEL_SCRIP_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
)
_NIFTY_OPTION_SYMBOL_RE = re.compile(r"^NIFTY(\d{2}[A-Z]{3}\d{2})(\d+)(CE|PE)$")
_NIFTY_FUT_SYMBOL_RE = re.compile(r"^NIFTY(\d{2}[A-Z]{3}\d{2})FUT$")
_DISALLOWED_NIFTY_VARIANTS = ("BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYIT", "NIFTYMID")


def is_valid_nifty_spot(symbol: Optional[str] = None, token: Optional[str] = None) -> bool:
    if token is not None and str(token).strip() == NIFTY_SPOT_TOKEN:
        return True
    if symbol is None:
        return False
    norm = str(symbol).strip().upper()
    return norm in {"NIFTY", "NIFTY 50", "NIFTY50", "NIFTY-I", "NSE:NIFTY", "NSE:NIFTY50"}


def is_valid_nifty_fno_symbol(symbol: str, exchange: Optional[str] = None) -> bool:
    """
    Strictly permits ONLY NIFTY F&O symbols (e.g. NIFTY27MAR2522500CE, NIFTY27MAR25FUT)
    or NIFTY Spot symbols. Explicitly rejects BANKNIFTY, FINNIFTY, MIDCPNIFTY, equities, etc.
    """
    if not symbol:
        return False
    sym = str(symbol).strip().upper()
    for bad in _DISALLOWED_NIFTY_VARIANTS:
        if bad in sym:
            return False

    if exchange is not None:
        exch = str(exchange).strip().upper()
        if exch in {"NSE", "NSE_CM"}:
            return is_valid_nifty_spot(symbol=sym)
        if exch not in {"NFO", "NSE_FO"}:
            return False

    if _NIFTY_OPTION_SYMBOL_RE.match(sym) or _NIFTY_FUT_SYMBOL_RE.match(sym):
        return True
    if is_valid_nifty_spot(symbol=sym) and (exchange is None or str(exchange).upper() in {"NSE", "NSE_CM"}):
        return True
    return False


def validate_nifty_payload(payload: dict) -> Tuple[bool, str]:
    """
    Validates an incoming tick/candle/signal payload to ensure it is strictly NIFTY or NIFTY F&O.
    """
    symbol = str(payload.get("symbol", payload.get("tradingsymbol", ""))).strip().upper()
    token = str(payload.get("token", payload.get("symboltoken", ""))).strip()
    exchange = payload.get("exchange") or payload.get("exchange_type")
    if isinstance(exchange, int):
        exchange = {1: "NSE_CM", 2: "NSE_FO"}.get(exchange, str(exchange))

    underlying = str(payload.get("underlying", "")).strip().upper()
    if underlying and underlying != "NIFTY":
        return False, f"Rejected non-NIFTY underlying: {underlying}"

    if token == NIFTY_SPOT_TOKEN and (not symbol or is_valid_nifty_spot(symbol=symbol, token=token)):
        return True, "OK"

    if symbol and is_valid_nifty_fno_symbol(symbol, exchange=str(exchange) if exchange else None):
        return True, "OK"

    # Allow token-only NSE_FO ticks if explicitly tagged NIFTY contract token in universe
    if not symbol and token == NIFTY_SPOT_TOKEN:
        return True, "OK"

    return False, f"Only NIFTY Spot / NIFTY F&O allowed (got symbol={symbol!r}, token={token!r}, exchange={exchange!r})"


class NiftyUniverse:
    """
    Manages NIFTY Spot + NIFTY NFO (Options & Futures) contract lookup.
    Supports Angel One OpenAPIScripMaster.json or deterministic synthetic contracts for offline/backtest.
    """

    def __init__(
        self,
        lot_size: int = 75,
        strike_step: int = 50,
        expiry_weekday: int = 3,
        scrip_cache_path: str = "data/nifty_scrip_master.json",
    ):
        self.lot_size = lot_size
        self.strike_step = strike_step
        self.expiry_weekday = expiry_weekday  # 3 = Thursday (configurable if NSE changes day)
        self.scrip_cache_path = scrip_cache_path
        self.contracts: Dict[str, OptionContract] = {}  # symbol -> OptionContract
        self.by_token: Dict[str, OptionContract] = {}
        self.expiries: List[str] = []

    def get_atm_strike(self, spot_price: float) -> float:
        return float(round(spot_price / self.strike_step) * self.strike_step)

    def get_strike_by_offset(self, spot_price: float, option_type: str, offset: str = "ATM") -> float:
        """
        offset examples:
        - 'ATM': nearest strike to spot
        - 'OTM': strike in [spot + 30, spot + 130] for CE, [spot - 130, spot - 30] for PE
        - 'ITM': strike in [spot - 130, spot - 30] for CE, [spot + 30, spot + 130] for PE
        - 'ITM1', 'ITM2', 'OTM1', 'OTM2', 'OTM3', 'OTM4': step-based offsets from ATM
        """
        atm = self.get_atm_strike(spot_price)
        opt = str(option_type or "").strip().upper()
        off = str(offset or "ATM").strip().upper()
        if off == "ATM":
            return atm

        if off in {"OTM", "ITM"}:
            if opt not in {"CE", "PE"}:
                return atm
            is_upper_band = (opt == "CE" and off == "OTM") or (opt == "PE" and off == "ITM")
            low = spot_price + 30.0 if is_upper_band else spot_price - 130.0
            high = spot_price + 130.0 if is_upper_band else spot_price - 30.0
            mid = (low + high) / 2.0
            step = float(self.strike_step)
            first = math.ceil(low / step) * step
            last = math.floor(high / step) * step
            if first <= last:
                candidates = []
                cur = first
                while cur <= last + 1e-9:
                    candidates.append(float(round(cur)))
                    cur += step
                return min(candidates, key=lambda s: (abs(s - mid), abs(s - spot_price)))
            return self.get_atm_strike(mid)

        m = re.match(r"^(ITM|OTM)(\d+)$", off)
        if not m:
            return atm
        kind, steps_str = m.group(1), m.group(2)
        steps = int(steps_str)
        delta = steps * self.strike_step

        if opt == "CE":
            return atm - delta if kind == "ITM" else atm + delta
        elif opt == "PE":
            return atm + delta if kind == "ITM" else atm - delta
        return atm

    def get_nearest_expiry_date(self, ref_date: Optional[datetime] = None, min_dte: int = 0) -> datetime:
        dt = ref_date or datetime.now()
        days_ahead = (self.expiry_weekday - dt.weekday()) % 7
        if days_ahead < min_dte:
            days_ahead += 7
        expiry_dt = dt + timedelta(days=days_ahead)
        return expiry_dt.replace(hour=15, minute=30, second=0, microsecond=0)

    def format_angel_expiry(self, dt: datetime) -> str:
        return dt.strftime("%d%b%y").upper()

    @staticmethod
    def parse_expiry_date(expiry_str: Optional[str]) -> Optional[datetime]:
        if not expiry_str:
            return None
        s = str(expiry_str).strip().upper()
        for fmt in ("%d%b%Y", "%d%b%y", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        return None

    def _normalize_expiry(
        self, expiry: Optional[str] = None, ref_date: Optional[datetime] = None, min_dte: int = 0
    ) -> Tuple[str, str]:
        """Returns (symbol_expiry_DDMMMYY, full_expiry_DDMMMYYYY)."""
        if expiry:
            parsed = self.parse_expiry_date(expiry)
            if parsed is not None:
                return parsed.strftime("%d%b%y").upper(), parsed.strftime("%d%b%Y").upper()
            up = str(expiry).strip().upper()
            return up, up
        exp_dt = self.get_nearest_expiry_date(ref_date, min_dte=min_dte)
        return exp_dt.strftime("%d%b%y").upper(), exp_dt.strftime("%d%b%Y").upper()

    def load_from_records(self, records: List[dict]) -> int:
        """Filters an Angel ScripMaster record list down to ONLY NIFTY NFO contracts."""
        loaded = 0
        expiry_dates = {}
        self.contracts.clear()
        self.by_token.clear()

        for row in records:
            if str(row.get("exch_seg", "")).upper() != "NFO":
                continue
            if str(row.get("name", "")).upper() != "NIFTY":
                continue
            inst_type = str(row.get("instrumenttype", "")).upper()
            if inst_type not in {"OPTIDX", "FUTIDX"}:
                continue

            symbol = str(row.get("symbol", "")).upper()
            if not is_valid_nifty_fno_symbol(symbol, exchange="NFO"):
                continue

            raw_strike = float(row.get("strike", 0) or 0)
            # Angel scrip master encodes strike * 100 (e.g. 2250000.000000 -> 22500)
            strike = raw_strike / 100.0 if raw_strike > 100000 else raw_strike
            if inst_type == "FUTIDX":
                opt_type = "FUT"
            elif symbol.endswith("CE"):
                opt_type = "CE"
            elif symbol.endswith("PE"):
                opt_type = "PE"
            else:
                continue

            expiry_raw = str(row.get("expiry", "")).strip().upper()
            lot = int(float(row.get("lotsize", self.lot_size) or self.lot_size))
            token = str(row.get("token", "")).strip()

            contract = OptionContract(
                symbol=symbol,
                token=token,
                strike=strike,
                option_type=opt_type,
                expiry=expiry_raw,
                lot_size=lot,
                exchange="NFO",
                underlying="NIFTY",
            )
            self.contracts[symbol] = contract
            if token:
                self.by_token[token] = contract
            loaded += 1

            if expiry_raw:
                for fmt in ("%d%b%Y", "%d%b%y"):
                    try:
                        expiry_dates[expiry_raw] = datetime.strptime(expiry_raw, fmt)
                        break
                    except ValueError:
                        pass

        self.expiries = [
            k for k, _ in sorted(expiry_dates.items(), key=lambda kv: kv[1])
        ]
        # Sync lot_size and expiry_weekday from live NIFTY option master when loaded
        opt_lots = [c.lot_size for c in self.contracts.values() if c.option_type in ("CE", "PE") and c.lot_size > 0]
        if opt_lots:
            self.lot_size = opt_lots[0]
        if self.expiries:
            first_dt = self.parse_expiry_date(self.expiries[0])
            if first_dt is not None:
                self.expiry_weekday = first_dt.weekday()
        return loaded

    def get_option_chain_contracts(
        self,
        spot_price: float,
        steps: int = 6,
        expiry: Optional[str] = None,
        ref_date: Optional[datetime] = None,
        min_dte: int = 0,
    ) -> List[OptionContract]:
        """Returns ATM +/- `steps` NIFTY CE and PE contracts for WebSocket subscription or NFO history fetch."""
        atm = self.get_atm_strike(spot_price)
        out: List[OptionContract] = []
        seen = set()
        for offset in range(-steps, steps + 1):
            strike = atm + offset * self.strike_step
            for opt_type in ("CE", "PE"):
                c = self.resolve_option_contract(
                    spot_price=spot_price,
                    option_type=opt_type,
                    explicit_strike=strike,
                    expiry=expiry,
                    ref_date=ref_date,
                    min_dte=min_dte,
                )
                if c.symbol not in seen:
                    seen.add(c.symbol)
                    out.append(c)
        return out

    def load_scrip_master(self, download: bool = False) -> int:
        if os.path.exists(self.scrip_cache_path) and not download:
            with open(self.scrip_cache_path, "r") as f:
                data = json.load(f)
            return self.load_from_records(data)

        if download:
            try:
                resp = requests.get(ANGEL_SCRIP_MASTER_URL, timeout=30)
                resp.raise_for_status()
                all_records = resp.json()
                nifty_only = [
                    r for r in all_records
                    if str(r.get("exch_seg", "")).upper() == "NFO"
                    and str(r.get("name", "")).upper() == "NIFTY"
                ]
                os.makedirs(os.path.dirname(self.scrip_cache_path) or ".", exist_ok=True)
                with open(self.scrip_cache_path, "w") as f:
                    json.dump(nifty_only, f)
                return self.load_from_records(nifty_only)
            except Exception:
                if os.path.exists(self.scrip_cache_path):
                    with open(self.scrip_cache_path, "r") as f:
                        data = json.load(f)
                    return self.load_from_records(data)
                raise
        return 0

    def resolve_option_contract(
        self,
        spot_price: float,
        option_type: str,
        strike_offset: str = "ATM",
        expiry: Optional[str] = None,
        ref_date: Optional[datetime] = None,
        explicit_strike: Optional[float] = None,
        min_dte: int = 0,
    ) -> OptionContract:
        opt_type = option_type.upper()
        strike = (
            float(explicit_strike)
            if explicit_strike is not None
            else self.get_strike_by_offset(spot_price, opt_type, strike_offset)
        )

        # Try loaded Angel ScripMaster first
        if self.contracts:
            if expiry:
                sym_exp, full_exp = self._normalize_expiry(expiry, ref_date, min_dte=min_dte)
                target_expiries = list(dict.fromkeys([expiry.upper(), full_exp, sym_exp]))
            else:
                target_expiries = self._active_expiries(ref_date, min_dte=min_dte)

            for exp in target_expiries:
                exp_dt_target = self.parse_expiry_date(exp)
                for c in self.contracts.values():
                    if c.option_type != opt_type or abs(c.strike - strike) >= 0.01:
                        continue
                    if c.expiry == exp:
                        return c
                    if exp_dt_target is not None:
                        c_dt = self.parse_expiry_date(c.expiry)
                        if c_dt is not None and c_dt.date() == exp_dt_target.date():
                            return c
            # Fallback match any nearest expiry respecting min_dte if possible
            ref_d = (ref_date or datetime.now()).date()
            for c in self.contracts.values():
                if c.option_type == opt_type and abs(c.strike - strike) < 0.01:
                    c_dt = self.parse_expiry_date(c.expiry)
                    if c_dt is None or (c_dt.date() - ref_d).days >= min_dte:
                        return c
            for c in self.contracts.values():
                if c.option_type == opt_type and abs(c.strike - strike) < 0.01:
                    return c

        # Deterministic synthetic contract for paper/backtest without scrip master
        sym_exp, full_exp = self._normalize_expiry(expiry, ref_date, min_dte=min_dte)
        strike_int = int(round(strike))
        sym = f"NIFTY{sym_exp}{strike_int}{opt_type}"
        syn_token = f"SYN_{sym_exp}_{strike_int}_{opt_type}"
        return OptionContract(
            symbol=sym,
            token=syn_token,
            strike=float(strike_int),
            option_type=opt_type,
            expiry=full_exp,
            lot_size=self.lot_size,
            exchange="NFO",
            underlying="NIFTY",
        )

    def _active_expiries(self, ref_date: Optional[datetime] = None, min_dte: int = 0) -> List[str]:
        ref = (ref_date or datetime.now()).date()
        valid = []
        for exp in self.expiries:
            dt = self.parse_expiry_date(exp)
            if dt is not None and (dt.date() - ref).days >= min_dte:
                valid.append(exp)
        return valid or self.expiries

    def get_monthly_expiry(self, ref_date: Optional[datetime] = None, min_dte: int = 1) -> Optional[str]:
        """Return the last expiry of the nearest active calendar month (monthly expiry)."""
        ref_d = (ref_date or datetime.now()).date()
        by_month: Dict[tuple, List[tuple]] = {}
        for exp in self.expiries:
            dt = self.parse_expiry_date(exp)
            if dt is None or (dt.date() - ref_d).days < min_dte:
                continue
            by_month.setdefault((dt.year, dt.month), []).append((dt.date(), exp))
        if not by_month:
            return None
        first_ym = sorted(by_month.keys())[0]
        return max(by_month[first_ym], key=lambda x: x[0])[1]

    def get_nearest_futures_contract(self, as_of_date: Optional[datetime] = None) -> Optional[OptionContract]:
        """Return the nearest non-expired NIFTY Futures (FUTIDX) contract."""
        ref = (as_of_date or datetime.now()).date()
        futs = []
        for c in self.contracts.values():
            if c.option_type != "FUT":
                continue
            exp_dt = self.parse_expiry_date(c.expiry)
            if exp_dt is not None and exp_dt.date() >= ref:
                futs.append((exp_dt, c))
        if not futs:
            return None
        futs.sort(key=lambda x: x[0])
        return futs[0][1]
