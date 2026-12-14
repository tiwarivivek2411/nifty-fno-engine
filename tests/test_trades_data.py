"""Tests for the trades-page payload builder."""
import csv
import os

from src.trades_data import build_trades_payload, is_safe_key

HEADER = [
    "event_type", "timestamp", "position_id", "algo_name", "execution_mode",
    "sl_tp_preset", "bias", "leg_seq", "leg_role", "side", "symbol", "token",
    "option_type", "strike", "expiry", "lots", "qty", "entry_price",
    "exit_price", "spot_price", "capital_allocated", "margin_used",
    "naked_margin_estimate", "margin_saved", "gross_pnl", "charges", "net_pnl",
    "net_pnl_pct", "status", "exit_reason", "account_balance_after",
]


def _row(**overrides):
    base = {
        "event_type": "ENTRY", "timestamp": "2026-12-11 09:30:00",
        "position_id": "POS-1", "algo_name": "Stoch_14_3",
        "execution_mode": "PLAIN_OPTION_BUY", "sl_tp_preset": "SL50_TP100",
        "bias": "BULLISH", "leg_seq": "1", "leg_role": "MAIN", "side": "BUY",
        "symbol": "NIFTY15DEC2625700CE", "token": "52796", "option_type": "CE",
        "strike": "25700.0", "expiry": "15DEC2026", "lots": "5", "qty": "325",
        "entry_price": "132.45", "exit_price": "", "spot_price": "25603.65",
        "capital_allocated": "43046.25", "margin_used": "43046.25",
        "naked_margin_estimate": "0", "margin_saved": "0", "gross_pnl": "0",
        "charges": "0", "net_pnl": "0", "net_pnl_pct": "0", "status": "OPEN",
        "exit_reason": "", "account_balance_after": "1000000.0",
    }
    base.update(overrides)
    return base


def _write(tmp_path, rows, key="stochastic__PLAIN_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM"):
    path = os.path.join(tmp_path, f"{key}.csv")
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_is_safe_key():
    assert is_safe_key("stochastic__PLAIN_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM")
    assert not is_safe_key("")
    assert not is_safe_key("../etc/passwd")
    assert not is_safe_key("a/b")
    assert not is_safe_key("a b")


def test_closed_trade_is_folded_and_summarised(tmp_path):
    key = "stochastic__PLAIN_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM"
    path = _write(
        tmp_path,
        [
            _row(),
            _row(
                event_type="EXIT", timestamp="2026-12-11 10:40:00", side="SELL",
                entry_price="132.45", exit_price="143.85", charges="111.84",
                net_pnl="3593.16", net_pnl_pct="8.35", status="CLOSED",
                exit_reason="SIGNAL_REVERSE_TO_BEARISH",
                account_balance_after="1003593.16",
            ),
        ],
        key=key,
    )

    payload = build_trades_payload(path, key)

    assert payload is not None
    assert payload["algo"] == "Stoch_14_3"
    assert payload["timeframe"] == "5m"
    assert payload["dte_mode"] == "NO_0DTE"
    assert payload["strike_offset"] == "OTM"
    assert payload["summary"]["closed_trades"] == 1
    assert payload["summary"]["wins"] == 1
    assert payload["summary"]["win_rate_pct"] == 100.0
    assert payload["summary"]["realized_pnl"] == 3593.16
    assert payload["summary"]["open_positions"] == 0
    trade = payload["trades"][0]
    assert trade["status"] == "CLOSED"
    assert trade["entry_price"] == 132.45
    assert trade["exit_price"] == 143.85
    assert trade["symbols"] == ["NIFTY15DEC2625700CE"]
    assert trade["duration_min"] == 70


def test_hedged_legs_are_folded_into_one_trade(tmp_path):
    key = "stochastic__HEDGED_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM"
    path = _write(
        tmp_path,
        [
            _row(leg_role="MAIN", symbol="NIFTY15DEC2625700CE", qty="325",
                 capital_allocated="43046.25"),
            _row(leg_role="HEDGE", leg_seq="2", symbol="NIFTY15DEC2625800CE",
                 qty="325", entry_price="80.0", capital_allocated="26000.0"),
            _row(event_type="EXIT", leg_role="MAIN", exit_price="143.85",
                 net_pnl="3593.16", charges="111.84", status="CLOSED",
                 exit_reason="TARGET"),
            _row(event_type="EXIT", leg_role="HEDGE", leg_seq="2",
                 symbol="NIFTY15DEC2625800CE", exit_price="60.0",
                 net_pnl="-6500.0", charges="90.0", status="CLOSED",
                 exit_reason="TARGET"),
        ],
        key=key,
    )

    payload = build_trades_payload(path, key)
    assert payload["summary"]["closed_trades"] == 1
    # Two legs, one position: the exit P&L is summed.
    assert payload["summary"]["realized_pnl"] == -2906.84
    trade = payload["trades"][0]
    assert trade["legs"] == 2
    assert len(trade["symbols"]) == 2
    assert trade["net_pnl"] == -2906.84


def test_open_position_is_listed_but_not_counted_as_closed(tmp_path):
    key = "stochastic__PLAIN_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM"
    path = _write(tmp_path, [_row()], key=key)

    payload = build_trades_payload(path, key)
    assert payload["summary"]["closed_trades"] == 0
    assert payload["summary"]["open_positions"] == 1
    assert payload["summary"]["realized_pnl"] == 0.0
    assert payload["trades"][0]["status"] == "OPEN"


def test_missing_ledger_returns_none(tmp_path):
    assert build_trades_payload(os.path.join(tmp_path, "nope.csv"), "nope") is None


def test_daily_pnl_series_and_drawdown(tmp_path):
    from src.trades_data import daily_pnl_series

    key = "stochastic__PLAIN_OPTION_BUY__SL50_TP100__5m__NO_0DTE__OTM"
    path = _write(
        tmp_path,
        [
            _row(event_type="EXIT", timestamp="2026-12-11 09:30:00", net_pnl="500"),
            _row(event_type="EXIT", timestamp="2026-12-11 14:00:00", net_pnl="-700"),
            _row(event_type="EXIT", timestamp="2026-12-14 10:00:00", net_pnl="900"),
            # ENTRY rows must not count toward the daily series.
            _row(timestamp="2026-12-14 11:00:00", net_pnl="12345"),
        ],
        key=key,
    )

    series = daily_pnl_series(path, starting_balance=1_000_000.0)
    assert [d["date"] for d in series["days"]] == ["2026-12-11", "2026-12-14"]
    assert [d["pnl"] for d in series["days"]] == [-200.0, 900.0]
    assert [d["cum"] for d in series["days"]] == [-200.0, 700.0]
    # Peak 0 -> trough -200 is the deepest dip.
    assert series["max_drawdown"] == 200.0
    assert series["max_drawdown_pct"] == 0.02
    assert daily_pnl_series(os.path.join(tmp_path, "missing.csv"))["days"] == []
