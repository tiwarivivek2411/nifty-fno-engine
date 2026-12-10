import csv
import json
import os
import threading
from typing import Dict, List, Optional

from .models import Position


CSV_COLUMNS = [
    "event_type",
    "timestamp",
    "position_id",
    "algo_name",
    "execution_mode",
    "sl_tp_preset",
    "bias",
    "leg_seq",
    "leg_role",
    "side",
    "symbol",
    "token",
    "option_type",
    "strike",
    "expiry",
    "lots",
    "qty",
    "entry_price",
    "exit_price",
    "spot_price",
    "capital_allocated",
    "margin_used",
    "naked_margin_estimate",
    "margin_saved",
    "gross_pnl",
    "charges",
    "net_pnl",
    "net_pnl_pct",
    "status",
    "exit_reason",
    "account_balance_after",
]


class PaperTradeLedger:
    """
    Durable file-backed paper trading ledger.
    Writes every BUY/SELL leg entry and exit to CSV (`paper_trades.csv`),
    structured JSONL (`trades.jsonl`), and current portfolio snapshot (`portfolio_state.json`)
    so P&L can be audited and confirmed at any time.
    """

    def __init__(
        self,
        starting_balance: float = 1_000_000.0,
        csv_path: str = "data/paper_trades/paper_trades.csv",
        jsonl_path: str = "data/paper_trades/trades.jsonl",
        state_path: str = "data/paper_trades/portfolio_state.json",
        reset_on_init: bool = False,
    ):
        self.starting_balance = float(starting_balance)
        self.csv_path = csv_path
        self.jsonl_path = jsonl_path
        self.state_path = state_path
        self._lock = threading.Lock()

        for p in (self.csv_path, self.jsonl_path, self.state_path):
            parent = os.path.dirname(p)
            if parent:
                os.makedirs(parent, exist_ok=True)

        if reset_on_init:
            for p in (self.csv_path, self.jsonl_path, self.state_path):
                if os.path.exists(p):
                    os.remove(p)

        self._ensure_csv_header()

    def _ensure_csv_header(self) -> None:
        if not os.path.exists(self.csv_path) or os.path.getsize(self.csv_path) == 0:
            with open(self.csv_path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
                writer.writeheader()

    def record_entry(self, position: Position, account_balance: float) -> None:
        with self._lock:
            for leg in sorted(position.legs, key=lambda l: l.execution_seq):
                row = {
                    "event_type": "ENTRY",
                    "timestamp": position.entry_time,
                    "position_id": position.position_id,
                    "algo_name": position.algo_name,
                    "execution_mode": position.execution_mode.value,
                    "sl_tp_preset": position.sl_tp_preset,
                    "bias": position.bias,
                    "leg_seq": leg.execution_seq,
                    "leg_role": leg.leg_role,
                    "side": leg.side,
                    "symbol": leg.contract.symbol,
                    "token": leg.contract.token,
                    "option_type": leg.contract.option_type,
                    "strike": leg.contract.strike,
                    "expiry": leg.contract.expiry,
                    "lots": leg.lots,
                    "qty": leg.qty,
                    "entry_price": round(leg.entry_price, 2),
                    "exit_price": "",
                    "spot_price": round(position.entry_spot, 2),
                    "capital_allocated": round(position.capital_allocated, 2),
                    "margin_used": round(position.margin_used, 2),
                    "naked_margin_estimate": round(position.naked_margin_estimate, 2),
                    "margin_saved": round(position.margin_saved, 2),
                    "gross_pnl": 0.0,
                    "charges": 0.0,
                    "net_pnl": 0.0,
                    "net_pnl_pct": 0.0,
                    "status": "OPEN",
                    "exit_reason": "",
                    "account_balance_after": round(account_balance, 2),
                }
                self._append_csv(row)
                self._append_jsonl(row)

    def record_exit(self, position: Position, account_balance_after: float) -> None:
        with self._lock:
            # On exit, close SELL legs BEFORE BUY legs so hedged protection stays intact!
            exit_ordered_legs = sorted(
                position.legs,
                key=lambda l: (0 if l.side == "SELL" else 1, -l.execution_seq),
            )
            basis = max(position.margin_used, position.capital_allocated, 1.0)
            n_legs = len(exit_ordered_legs)

            leg_gross_list = []
            for leg in exit_ordered_legs:
                exit_px = leg.exit_price if leg.exit_price is not None else leg.current_price
                leg_gross = (
                    (exit_px - leg.entry_price) * leg.qty
                    if leg.side == "BUY"
                    else (leg.entry_price - exit_px) * leg.qty
                )
                leg_gross_list.append(round(leg_gross, 2))

            # Allocate charges per leg so sum(charges) == position.charges and sum(net_pnl) == position.net_pnl
            total_charges = round(position.charges, 2)
            leg_charges_list = []
            running_charges = 0.0
            for idx in range(n_legs):
                if idx == n_legs - 1:
                    c = round(total_charges - running_charges, 2)
                else:
                    c = round(total_charges / n_legs, 2)
                    running_charges = round(running_charges + c, 2)
                leg_charges_list.append(c)

            target_total_net = round(position.net_pnl, 2)
            running_net = 0.0

            for idx, leg in enumerate(exit_ordered_legs, start=1):
                exit_px = leg.exit_price if leg.exit_price is not None else leg.current_price
                leg_gross = leg_gross_list[idx - 1]
                leg_charges = leg_charges_list[idx - 1]
                if idx == n_legs:
                    leg_net = round(target_total_net - running_net, 2)
                else:
                    leg_net = round(leg_gross - leg_charges, 2)
                    running_net = round(running_net + leg_net, 2)

                exit_side = "SELL" if leg.side == "BUY" else "BUY"
                row = {
                    "event_type": "EXIT",
                    "timestamp": position.exit_time or "",
                    "position_id": position.position_id,
                    "algo_name": position.algo_name,
                    "execution_mode": position.execution_mode.value,
                    "sl_tp_preset": position.sl_tp_preset,
                    "bias": position.bias,
                    "leg_seq": idx,
                    "leg_role": leg.leg_role,
                    "side": exit_side,
                    "symbol": leg.contract.symbol,
                    "token": leg.contract.token,
                    "option_type": leg.contract.option_type,
                    "strike": leg.contract.strike,
                    "expiry": leg.contract.expiry,
                    "lots": leg.lots,
                    "qty": leg.qty,
                    "entry_price": round(leg.entry_price, 2),
                    "exit_price": round(exit_px, 2),
                    "spot_price": round(position.current_spot, 2),
                    "capital_allocated": round(position.capital_allocated, 2),
                    "margin_used": round(position.margin_used, 2),
                    "naked_margin_estimate": round(position.naked_margin_estimate, 2),
                    "margin_saved": round(position.margin_saved, 2),
                    "gross_pnl": leg_gross,
                    "charges": leg_charges,
                    "net_pnl": leg_net,
                    "net_pnl_pct": round((leg_net / basis) * 100.0, 2),
                    "status": "CLOSED",
                    "exit_reason": position.exit_reason or "",
                    "account_balance_after": round(account_balance_after, 2),
                }
                self._append_csv(row)
                self._append_jsonl(row)

    def write_portfolio_state(self, state_dict: Dict) -> None:
        with self._lock:
            tmp_path = f"{self.state_path}.tmp"
            with open(tmp_path, "w") as f:
                json.dump(state_dict, f, indent=2)
            os.replace(tmp_path, self.state_path)

    def read_trades_csv(self) -> List[dict]:
        with self._lock:
            if not os.path.exists(self.csv_path):
                return []
            with open(self.csv_path, "r", newline="") as f:
                return list(csv.DictReader(f))

    def read_portfolio_state(self) -> Optional[dict]:
        with self._lock:
            if not os.path.exists(self.state_path):
                return None
            with open(self.state_path, "r") as f:
                return json.load(f)

    def _append_csv(self, row: dict) -> None:
        self._ensure_csv_header()
        with open(self.csv_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
            writer.writerow(row)

    def _append_jsonl(self, row: dict) -> None:
        with open(self.jsonl_path, "a") as f:
            f.write(json.dumps(row) + "\n")
