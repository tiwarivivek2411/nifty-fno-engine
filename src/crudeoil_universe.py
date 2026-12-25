"""MCX Crude Oil (CRUDEOIL / CRUDEOILM) universe for opt-in commodity backtesting."""

from datetime import datetime
import json
import os
from typing import Dict, List, Optional
import urllib.request

from .models import OptionContract


class CrudeOilUniverse:
    """
    Isolated MCX CRUDEOIL / CRUDEOILM futures & options universe.
    Implements the same resolution interface as NiftyUniverse so
    NiftyFNOBacktester can backtest all algorithms on Crude Oil cleanly.
    """

    SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

    def __init__(
        self,
        symbol_root: str = "CRUDEOIL",
        lot_size: int = 100,
        strike_step: int = 50,
        scrip_cache_path: str = "data/mcx_crudeoil_master.json",
    ) -> None:
        self.symbol_root = symbol_root.upper()
        self.lot_size = int(lot_size)
        self.strike_step = int(strike_step)
        self.scrip_cache_path = scrip_cache_path
        self.contracts: Dict[str, OptionContract] = {}
        self.by_token: Dict[str, OptionContract] = {}
        self.futures: List[OptionContract] = []
        self.expiries: List[str] = []

    @staticmethod
    def parse_expiry_date(expiry_str: Optional[str]) -> Optional[datetime]:
        if not expiry_str:
            return None
        for fmt in ("%d%b%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(str(expiry_str).strip().upper(), fmt)
            except ValueError:
                continue
        return None

    def load_from_records(self, records: List[dict]) -> int:
        self.contracts.clear()
        self.by_token.clear()
        self.futures.clear()
        exp_set = set()

        for rec in records:
            if rec.get("exch_seg") != "MCX":
                continue
            name = str(rec.get("name", "")).upper()
            if name != self.symbol_root:
                continue
            itype = str(rec.get("instrumenttype", "")).upper()
            sym = str(rec.get("symbol", "")).upper()
            tok = str(rec.get("token", ""))
            exp = str(rec.get("expiry", "")).upper()
            lot = int(float(rec.get("lotsize") or self.lot_size))

            if itype == "FUTCOM":
                fc = OptionContract(
                    symbol=sym,
                    token=tok,
                    expiry=exp,
                    strike=0.0,
                    option_type="FUT",
                    lot_size=lot,
                    exchange="MCX",
                )
                self.futures.append(fc)
                self.by_token[tok] = fc
                continue

            if itype != "OPTFUT":
                continue
            opt_type = "CE" if sym.endswith("CE") else "PE" if sym.endswith("PE") else ""
            if not opt_type:
                continue
            raw_strike = float(rec.get("strike") or 0.0)
            strike = raw_strike / 100.0 if raw_strike > 50000 else raw_strike
            oc = OptionContract(
                symbol=sym,
                token=tok,
                expiry=exp,
                strike=strike,
                option_type=opt_type,
                lot_size=lot,
                exchange="MCX",
            )
            self.contracts[sym] = oc
            self.by_token[tok] = oc
            if exp:
                exp_set.add(exp)

        self.futures.sort(key=lambda c: self.parse_expiry_date(c.expiry) or datetime.max)
        self.expiries = sorted(exp_set, key=lambda e: self.parse_expiry_date(e) or datetime.max)
        return len(self.contracts)

    def load_scrip_master(self, download: bool = False) -> int:
        records: List[dict] = []
        if os.path.isfile(self.scrip_cache_path) and not download:
            with open(self.scrip_cache_path, "r", encoding="utf-8") as fh:
                records = json.load(fh)
        elif download:
            with urllib.request.urlopen(self.SCRIP_MASTER_URL, timeout=20) as resp:
                all_recs = json.loads(resp.read().decode("utf-8"))
            records = [
                r
                for r in all_recs
                if r.get("exch_seg") == "MCX" and str(r.get("name", "")).upper() in ("CRUDEOIL", "CRUDEOILM")
            ]
            os.makedirs(os.path.dirname(os.path.abspath(self.scrip_cache_path)), exist_ok=True)
            with open(self.scrip_cache_path, "w", encoding="utf-8") as fh:
                json.dump(records, fh)
        return self.load_from_records(records)

    def get_atm_strike(self, spot_price: float) -> float:
        return round(float(spot_price) / self.strike_step) * self.strike_step

    def get_strike_by_offset(self, spot_price: float, option_type: str, offset: str = "ATM") -> float:
        atm = self.get_atm_strike(spot_price)
        off = str(offset or "ATM").strip().upper()
        opt = option_type.upper()
        if off == "ATM":
            return atm
        if off == "OTM":
            return atm + self.strike_step if opt == "CE" else atm - self.strike_step
        if off == "ITM":
            return atm - self.strike_step if opt == "CE" else atm + self.strike_step
        return atm

    def _active_expiries(self, ref_date: Optional[datetime] = None, min_dte: int = 0) -> List[str]:
        ref_d = (ref_date or datetime.now()).date()
        valid = []
        for exp in self.expiries:
            dt = self.parse_expiry_date(exp)
            if dt is None:
                continue
            if (dt.date() - ref_d).days >= min_dte:
                valid.append(exp)
        return valid or list(self.expiries)

    def get_nearest_futures_contract(self, as_of_date: Optional[datetime] = None) -> Optional[OptionContract]:
        ref_d = (as_of_date or datetime.now()).date()
        for fc in self.futures:
            dt = self.parse_expiry_date(fc.expiry)
            if dt is not None and dt.date() >= ref_d:
                return fc
        return self.futures[0] if self.futures else None

    def resolve_option_contract(
        self,
        spot_price: float,
        option_type: str,
        strike_offset: str = "ATM",
        explicit_strike: Optional[float] = None,
        expiry: Optional[str] = None,
        ref_date: Optional[datetime] = None,
        min_dte: int = 0,
    ) -> OptionContract:
        opt = option_type.upper()
        target_strike = float(explicit_strike) if explicit_strike is not None else self.get_strike_by_offset(spot_price, opt, strike_offset)
        expiries = [expiry] if expiry else self._active_expiries(ref_date=ref_date, min_dte=min_dte)

        for exp in expiries:
            for c in self.contracts.values():
                if c.expiry == exp and c.option_type == opt and abs(c.strike - target_strike) < 1e-6:
                    return c
        raise ValueError(f"No MCX {self.symbol_root} contract for {opt} {target_strike} ({expiries[:2]})")
