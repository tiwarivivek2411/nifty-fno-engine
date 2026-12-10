from datetime import datetime
from typing import Dict, Optional

from flask import Flask, jsonify, request

from .data_feed import NiftyTickToCandleAggregator
from .engine import PaperTradingEngine
from .nifty_universe import NIFTY_SPOT_TOKEN, validate_nifty_payload


def create_webhook_app(
    engines: Dict[str, PaperTradingEngine],
    webhook_secret: str = "",
    interval: str = "FIVE_MINUTE",
) -> Flask:
    """
    Creates the Flask webhook server for receiving live NIFTY F&O ticks,
    candles, and external signals (e.g. TradingView / Angel WebSocket relay),
    updating paper trades and confirming P&L to disk.
    """
    app = Flask(__name__)
    app.config["ENGINES"] = engines

    def _on_aggregated_candle(candle: dict):
        for eng in engines.values():
            eng.on_candle(candle)

    aggregator = NiftyTickToCandleAggregator(interval=interval, on_candle=_on_aggregated_candle)
    app.config["AGGREGATOR"] = aggregator

    def _is_authorized() -> bool:
        if not webhook_secret:
            return True
        hdr = request.headers.get("X-Webhook-Secret", "")
        auth = request.headers.get("Authorization", "")
        bearer = auth.replace("Bearer ", "").strip() if auth.startswith("Bearer ") else ""
        return hdr == webhook_secret or bearer == webhook_secret

    @app.get("/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "universe": "NIFTY_FNO_ONLY",
                "engines": list(engines.keys()),
            }
        )

    @app.post("/webhook/tick")
    def webhook_tick():
        if not _is_authorized():
            return jsonify({"error": "Unauthorized"}), 401

        payload = request.get_json(silent=True) or {}
        ok, reason = validate_nifty_payload(payload)
        if not ok:
            return jsonify({"error": reason}), 400

        symbol = str(payload.get("symbol", "NIFTY")).upper()
        token = str(payload.get("token", "")).strip()
        ltp = payload.get("ltp") or payload.get("last_traded_price") or payload.get("price")
        if ltp is None:
            return jsonify({"error": "Missing ltp/price"}), 400
        ltp = float(ltp)
        if ltp <= 0:
            return jsonify({"error": "Price must be positive"}), 400

        quotes = dict(payload.get("option_quotes") or {})
        # If tick itself is for a NIFTY NFO option contract, update option quote directly
        if token != NIFTY_SPOT_TOKEN and symbol not in {"NIFTY", "NIFTY 50", "NIFTY50"}:
            quotes[symbol] = ltp
            if token:
                quotes[token] = ltp

        spot = float(payload.get("spot_price") or (ltp if token == NIFTY_SPOT_TOKEN or symbol in {"NIFTY", "NIFTY 50", "NIFTY50"} else 0.0))
        ts = payload.get("timestamp")

        results = {}
        for name, eng in engines.items():
            eff_spot = spot if spot > 0 else eng.last_spot
            if quotes:
                for qk, qv in quotes.items():
                    eng.quote_provider.update_quote(qk, float(qv))
            if eff_spot > 0:
                results[name] = eng.on_tick(eff_spot, quotes=quotes, timestamp=ts)

        completed_candle = None
        if spot > 0:
            vol = float(payload.get("volume", 0.0) or 0.0)
            dt = None
            if ts:
                try:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    dt = None
            completed_candle = aggregator.process_tick(spot, volume=vol, ts=dt)

        return jsonify(
            {
                "status": "processed",
                "symbol": symbol,
                "completed_candle": completed_candle,
                "engines": results,
            }
        )

    @app.post("/webhook/candle")
    def webhook_candle():
        if not _is_authorized():
            return jsonify({"error": "Unauthorized"}), 401

        payload = request.get_json(silent=True) or {}
        if "symbol" not in payload and "token" not in payload:
            payload = {**payload, "symbol": "NIFTY", "token": NIFTY_SPOT_TOKEN}

        ok, reason = validate_nifty_payload(payload)
        if not ok:
            return jsonify({"error": reason}), 400

        required = ("open", "high", "low", "close")
        if not all(k in payload for k in required):
            return jsonify({"error": f"Missing OHLC fields: {required}"}), 400

        candle = {
            "timestamp": payload.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            "open": float(payload["open"]),
            "high": float(payload["high"]),
            "low": float(payload["low"]),
            "close": float(payload["close"]),
            "volume": float(payload.get("volume", 0.0) or 0.0),
        }
        quotes = payload.get("option_quotes") or {}
        expiry = payload.get("expiry")

        results = {
            name: eng.on_candle(candle, quotes=quotes, expiry=expiry)
            for name, eng in engines.items()
        }
        return jsonify({"status": "processed", "engines": results})

    @app.post("/webhook/signal")
    def webhook_signal():
        """
        Accepts direct external NIFTY directional signal webhooks (e.g. TradingView):
        { "symbol": "NIFTY", "bias": "BULLISH", "spot_price": 24500, "option_quotes": {...} }
        """
        if not _is_authorized():
            return jsonify({"error": "Unauthorized"}), 401

        payload = request.get_json(silent=True) or {}
        if "symbol" not in payload and "token" not in payload:
            payload = {**payload, "symbol": "NIFTY", "token": NIFTY_SPOT_TOKEN}

        ok, reason = validate_nifty_payload(payload)
        if not ok:
            return jsonify({"error": reason}), 400

        bias = str(payload.get("bias") or payload.get("action") or "").upper().strip()
        if bias == "BUY":
            bias = "BULLISH"
        elif bias == "SELL":
            bias = "BEARISH"
        if bias not in {"BULLISH", "BEARISH", "EXIT", "FLAT"}:
            return jsonify({"error": f"Invalid bias/action: {bias!r}"}), 400

        spot = float(payload.get("spot_price") or payload.get("close") or payload.get("price") or 0.0)
        if spot <= 0:
            return jsonify({"error": "Missing valid spot_price/close/price"}), 400

        ts = payload.get("timestamp") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        quotes = payload.get("option_quotes") or {}
        expiry = payload.get("expiry")

        results = {}
        for name, eng in engines.items():
            dt = eng._parse_dt(ts)
            eng._update_quotes(quotes)
            eng.last_spot = spot
            eng.last_timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
            eng._refresh_open_positions(spot, dt)

            if bias in {"EXIT", "FLAT"}:
                closed = eng.square_off_all(reason="WEBHOOK_EXIT", timestamp=eng.last_timestamp)
                results[name] = {"action": "SQUARED_OFF", "closed": [p.position_id for p in closed]}
            else:
                for pos in list(eng.open_positions):
                    if pos.bias != bias:
                        eng._close_position(pos, eng.last_timestamp, f"WEBHOOK_REVERSE_TO_{bias}")
                opened = None
                if not any(p.bias == bias for p in eng.open_positions):
                    opened = eng._open_position(
                        bias=bias,
                        spot_price=spot,
                        ts_str=eng.last_timestamp,
                        current_dt=dt,
                        expiry=expiry,
                    )
                eng._sync_state()
                results[name] = {
                    "action": bias,
                    "opened": opened.position_id if opened else None,
                    "account_value": eng.account_value,
                }

        return jsonify({"status": "processed", "engines": results})

    @app.post("/square-off")
    def square_off():
        if not _is_authorized():
            return jsonify({"error": "Unauthorized"}), 401
        res = {
            name: [p.position_id for p in eng.square_off_all("HTTP_SQUARE_OFF")]
            for name, eng in engines.items()
        }
        return jsonify({"status": "squared_off", "closed": res})

    @app.get("/positions")
    @app.get("/pnl")
    def pnl_summary():
        return jsonify({name: eng.get_summary() for name, eng in engines.items()})

    @app.get("/paper-trades")
    def paper_trades():
        out = {name: eng.ledger.read_trades_csv() for name, eng in engines.items()}
        return jsonify(out)

    return app
