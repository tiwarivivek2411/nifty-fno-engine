from datetime import datetime
import os
import threading
from urllib.parse import quote
from typing import Any, Callable, Dict, Optional

from flask import Flask, Response, jsonify, render_template_string, request

from .angel_client import AngelFNOClient
from .data_feed import NiftyTickToCandleAggregator, parse_timeframe, parse_timeframe_list
from .engine import PaperTradingEngine
from .leaderboard_ui import dedupe_and_rank, render_leaderboard_html
from .backtest_board import load_backtest_snapshot
from .nifty_universe import NIFTY_SPOT_TOKEN, is_valid_nifty_spot, validate_nifty_payload
from .orderflow_alerts import ORDERFLOW_ALGO_KEYS
from .strategy_factory import StrategyFactory
from .totp_notifier import extract_totp_code, parse_whatsapp_inbound
from .trades_data import build_trades_payload, daily_pnl_series, is_safe_key
from .trades_ui import render_trades_html


_MOBILE_TOTP_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1" />
  <title>NIFTY F&O Engine — Morning TOTP</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
           background: #0f172a; color: #f8fafc; margin: 0; padding: 24px 16px;
           display: flex; justify-content: center; }
    .card { width: 100%; max-width: 400px; background: #1e293b; border-radius: 16px;
            padding: 24px; box-shadow: 0 12px 32px rgba(0,0,0,0.4); }
    h1 { font-size: 1.25rem; margin: 0 0 8px; }
    .sub { color: #94a3b8; font-size: 0.9rem; margin-bottom: 18px; }
    .badge { display: inline-block; padding: 6px 12px; border-radius: 999px;
             font-size: 0.8rem; font-weight: 600; margin-bottom: 18px; }
    .badge.ok { background: #064e3b; color: #6ee7b7; }
    .badge.wait { background: #78350f; color: #fcd34d; }
    label { display: block; font-size: 0.85rem; color: #cbd5e1; margin-bottom: 6px; }
    input { width: 100%; box-sizing: border-box; padding: 14px; font-size: 1.4rem;
            letter-spacing: 0.35rem; text-align: center; border-radius: 10px;
            border: 1px solid #334155; background: #0f172a; color: #fff; margin-bottom: 14px; }
    input.secret { font-size: 1rem; letter-spacing: normal; text-align: left; }
    button { width: 100%; padding: 14px; font-size: 1rem; font-weight: 600;
             border: none; border-radius: 10px; background: #2563eb; color: #fff; cursor: pointer; }
    button:disabled { opacity: 0.6; }
    #msg { margin-top: 14px; font-size: 0.9rem; min-height: 20px; }
    .err { color: #fca5a5; }
    .oktxt { color: #6ee7b7; }
  </style>
</head>
<body>
  <div class="card">
    <h1>NIFTY F&amp;O Engine</h1>
    <div class="sub">Angel One SmartAPI Daily TOTP Login</div>
    <div id="statusBadge" class="badge {{ 'ok' if authenticated else 'wait' }}">
      {{ 'Authenticated for today' if authenticated else 'Waiting for 6-digit TOTP' }}
    </div>
    <form id="totpForm">
      <label for="totp">6-Digit Angel One TOTP</label>
      <input id="totp" name="totp" type="text" inputmode="numeric" pattern="[0-9]{6}"
             maxlength="6" autocomplete="one-time-code" placeholder="000000" required autofocus />
      {% if secret_required %}
      <label for="secret">Webhook Secret</label>
      <input id="secret" name="secret" class="secret" type="password" value="{{ prefill_secret }}"
             placeholder="Enter WEBHOOK_SECRET" required />
      {% endif %}
      <button id="btn" type="submit">Authenticate Today's Session</button>
    </form>
    <div id="msg"></div>
  </div>
  <script>
    const form = document.getElementById('totpForm');
    const msg = document.getElementById('msg');
    const btn = document.getElementById('btn');
    const badge = document.getElementById('statusBadge');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      btn.disabled = true;
      msg.className = '';
      msg.textContent = 'Verifying TOTP with Angel One...';
      const body = { totp: document.getElementById('totp').value.trim() };
      const secEl = document.getElementById('secret');
      if (secEl) body.secret = secEl.value.trim();
      try {
        const res = await fetch('/auth/totp', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
        const data = await res.json();
        if (res.ok) {
          msg.className = 'oktxt';
          msg.textContent = 'Authenticated! Session cached for today.';
          badge.className = 'badge ok';
          badge.textContent = 'Authenticated for today';
        } else {
          msg.className = 'err';
          msg.textContent = data.error || 'Authentication failed';
        }
      } catch (err) {
        msg.className = 'err';
        msg.textContent = 'Network error: ' + err.message;
      } finally {
        btn.disabled = false;
      }
    });
  </script>
</body>
</html>
"""


def _mask_client_code(code: Optional[str]) -> str:
    if not code:
        return ""
    s = str(code).strip()
    if len(s) <= 3:
        return "***"
    return f"{s[:2]}***{s[-2:]}"


def create_webhook_app(
    engines: Dict[str, PaperTradingEngine],
    webhook_secret: str = "",
    interval: str = "FIVE_MINUTE",
    angel_client: Optional[AngelFNOClient] = None,
    angel_client_factory: Optional[Callable[[], AngelFNOClient]] = None,
    totp_event: Optional[threading.Event] = None,
    totp_web_secret: str = "",
    tokens_path: str = "tokens.json",
    whatsapp_verify_token: str = "",
    whatsapp_allowed_from: str = "",
    notifier: Optional[Any] = None,
) -> Flask:
    """
    Creates the Flask webhook server for receiving live NIFTY F&O ticks,
    candles, and external signals (e.g. TradingView / Angel WebSocket relay),
    updating paper trades and confirming P&L to disk.
    """
    app = Flask(__name__)
    app.config["ENGINES"] = engines

    req_tfs = parse_timeframe_list(interval)
    default_tf = req_tfs[0]
    engines_by_tf: Dict[str, list] = {}
    for eng in engines.values():
        tf = getattr(eng, "timeframe", default_tf)
        engines_by_tf.setdefault(tf, []).append(eng)
    if not engines_by_tf:
        for tf in req_tfs:
            engines_by_tf[tf] = []

    aggregators: Dict[str, NiftyTickToCandleAggregator] = {}
    for tf, tf_engines in engines_by_tf.items():
        def _make_cb(target_engines):
            def _cb(candle: dict):
                for eng in target_engines:
                    eng.on_candle(candle)
            return _cb
        aggregators[tf] = NiftyTickToCandleAggregator(interval=tf, on_candle=_make_cb(tf_engines))

    app.config["AGGREGATORS"] = aggregators
    app.config["AGGREGATOR"] = aggregators.get(default_tf) or next(iter(aggregators.values()))
    agg_lock = threading.Lock()

    def _is_authorized() -> bool:
        if not webhook_secret:
            return True
        hdr = request.headers.get("X-Webhook-Secret", "")
        auth = request.headers.get("Authorization", "")
        bearer = auth.replace("Bearer ", "").strip() if auth.startswith("Bearer ") else ""
        return hdr == webhook_secret or bearer == webhook_secret

    def _effective_totp_secret() -> str:
        return totp_web_secret or webhook_secret

    def _is_totp_authorized(payload: Optional[dict] = None) -> bool:
        sec = _effective_totp_secret()
        if not sec:
            return True
        hdr = request.headers.get("X-Webhook-Secret", "")
        auth = request.headers.get("Authorization", "")
        bearer = auth.replace("Bearer ", "").strip() if auth.startswith("Bearer ") else ""
        qsec = request.args.get("secret", "")
        psec = str((payload or {}).get("secret", ""))
        fsec = str(request.form.get("secret", ""))
        return sec in {hdr, bearer, qsec, psec, fsec}

    def _resolve_angel_client() -> Optional[AngelFNOClient]:
        if angel_client is not None:
            return angel_client
        if angel_client_factory is not None:
            return angel_client_factory()
        api_key = (os.getenv("ANGEL_API_KEY") or os.getenv("SMART_API_KEY") or "").strip()
        client_code = (os.getenv("ANGEL_CLIENT_CODE") or os.getenv("CLIENT_CODE") or "").strip()
        password = (os.getenv("ANGEL_PASSWORD") or os.getenv("CLIENT_PASSWORD") or "").strip()
        totp_secret = (os.getenv("ANGEL_TOTP_SECRET") or os.getenv("TOTP_SECRET") or "").strip()
        if not all([api_key, client_code, password]):
            return None
        return AngelFNOClient(
            api_key=api_key,
            client_code=client_code,
            password=password,
            totp_secret=totp_secret,
            tokens_path=tokens_path,
        )

    def _authenticate_with_code(code: str, source: str = "web") -> tuple:
        client = _resolve_angel_client()
        if client is None:
            return False, 400, "Angel credentials are not configured on the server."
        try:
            client.login_with_totp(totp_code=code, use_cached_tokens=False)
        except ValueError as exc:
            return False, 400, str(exc)
        except Exception as exc:
            return False, 401, str(exc)
        if totp_event is not None:
            totp_event.set()
        if notifier is not None:
            try:
                if notifier.configured_channels():
                    notifier.send_confirmation(
                        f"Angel One TOTP verified via {source} for {datetime.now().strftime('%Y-%m-%d')}."
                    )
            except Exception:
                pass
        saved_at = (client.session_data or {}).get("savedAt") or datetime.now().isoformat()
        return True, 200, saved_at

    def _current_auth_status() -> dict:
        tpath = angel_client.tokens_path if angel_client is not None else tokens_path
        valid, data = AngelFNOClient.inspect_tokens(tpath)
        if not valid and angel_client is not None and getattr(angel_client, "auth_token", None):
            valid = True
            data = angel_client.session_data or {"clientCode": angel_client.client_code}
        return {
            "authenticated": bool(valid),
            "date": datetime.now().strftime("%Y-%m-%d"),
            "saved_at": data.get("savedAt") if valid else None,
            "masked_client_code": _mask_client_code(
                data.get("clientCode") or (angel_client.client_code if angel_client else "")
            ),
        }

    @app.get("/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "universe": "NIFTY_FNO_ONLY",
                "timeframes": sorted(aggregators.keys()),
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

        symbol = str(payload.get("symbol", payload.get("tradingsymbol", "NIFTY"))).upper()
        token = str(payload.get("token", payload.get("symboltoken", ""))).strip()
        ltp = None
        for key in ("ltp", "last_traded_price", "price"):
            if key in payload and payload[key] is not None:
                ltp = payload[key]
                break
        if ltp is None:
            return jsonify({"error": "Missing ltp/price"}), 400
        ltp = float(ltp)
        if ltp <= 0:
            return jsonify({"error": "Price must be positive"}), 400

        quotes = dict(payload.get("option_quotes") or {})
        is_spot = is_valid_nifty_spot(symbol=symbol, token=token)
        # If tick itself is for a NIFTY NFO option contract, update option quote directly
        if not is_spot:
            if symbol:
                quotes[symbol] = ltp
            if token:
                quotes[token] = ltp

        spot = float(payload.get("spot_price") or (ltp if is_spot else 0.0))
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
        completed_candles: Dict[str, Optional[dict]] = {}
        if spot > 0:
            vol = float(payload.get("volume", 0.0) or 0.0)
            dt = None
            if ts and engines:
                dt = next(iter(engines.values()))._parse_dt(ts)
            with agg_lock:
                for tf, agg in aggregators.items():
                    done = agg.process_tick(spot, volume=vol, ts=dt)
                    if done is not None:
                        completed_candles[tf] = done
                        if completed_candle is None:
                            completed_candle = done

        return jsonify(
            {
                "status": "processed",
                "symbol": symbol,
                "completed_candle": completed_candle,
                "completed_candles": completed_candles,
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
        req_tf = payload.get("timeframe") or payload.get("interval")
        target_tf = parse_timeframe(str(req_tf))[0] if req_tf else None

        results = {
            name: eng.on_candle(candle, quotes=quotes, expiry=expiry)
            for name, eng in engines.items()
            if target_tf is None or getattr(eng, "timeframe", default_tf) == target_tf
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

        results = {
            name: eng.apply_external_signal(
                bias=bias,
                spot_price=spot,
                timestamp=ts,
                quotes=quotes,
                expiry=expiry,
            )
            for name, eng in engines.items()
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

    @app.get("/leaderboard")
    def leaderboard():
        rows = StrategyFactory.build_leaderboard(engines)
        algo_filter = (request.args.get("algo") or "").strip().lower()
        if algo_filter:
            allowed_algos = set(ORDERFLOW_ALGO_KEYS) if algo_filter == "orderflow" else {
                a.strip() for a in algo_filter.split(",") if a.strip()
            }
            rows = [
                r for r in rows
                if str(r.get("strategy_key", "")).split("__", 1)[0].lower() in allowed_algos
            ]
        cap_filter = (request.args.get("capital") or "").strip().lower().replace(",", "")
        if cap_filter:
            if cap_filter.endswith("lakh") or cap_filter.endswith("lakhs"):
                target_cap = float(cap_filter.replace("lakhs", "").replace("lakh", "").strip()) * 100_000.0
            elif cap_filter.endswith("l"):
                target_cap = float(cap_filter[:-1].strip()) * 100_000.0
            else:
                target_cap = float(cap_filter)
            rows = [
                r for r in rows
                if abs(float(r.get("starting_balance") or 0.0) - target_cap) < 1.0
            ]
        # Attach the daily realized-P&L series only for the rows the dashboard
        # can display (its top-N, one per algorithm): reading 20 small ledgers
        # per request is cheap, reading all 10k would not be.
        try:
            per_algo = not bool(algo_filter or cap_filter)
            top_keys = {r.get("strategy_key") for r in dedupe_and_rank(rows, limit=20, per_algo=per_algo)}
            for row in rows:
                key = row.get("strategy_key")
                engine = engines.get(key) if key in top_keys else None
                if engine is None:
                    continue
                series = daily_pnl_series(
                    engine.ledger.csv_path,
                    starting_balance=engine.ledger.starting_balance,
                )
                row["daily"] = series["days"]
                row["max_drawdown"] = series["max_drawdown"]
                row["max_drawdown_pct"] = series["max_drawdown_pct"]
        except Exception:  # the leaderboard must keep working even if a ledger is mid-write
            pass
        return jsonify({"leaderboard": rows})

    @app.get("/top")
    @app.get("/leaderboard/top")
    def leaderboard_top():
        """Beautified top-20 dashboard (reads the same JSON as /leaderboard)."""
        return Response(
            render_leaderboard_html(api_url="/leaderboard", refresh_seconds=60, limit=20),
            mimetype="text/html",
        )

    @app.get("/leaderboard/orderflow")
    def leaderboard_orderflow():
        """Dedicated Orderflow algorithms dashboard."""
        return Response(
            render_leaderboard_html(
                api_url="/leaderboard?algo=orderflow",
                refresh_seconds=60,
                limit=20,
                title="NIFTY F&O — Orderflow Leaderboard",
                per_algo=False,
            ),
            mimetype="text/html",
        )

    @app.get("/leaderboard/1lakh")
    def leaderboard_1lakh():
        """Dedicated 1-Lakh capital cohort dashboard."""
        return Response(
            render_leaderboard_html(
                api_url="/leaderboard?capital=100000",
                refresh_seconds=60,
                limit=20,
                title="NIFTY F&O — 1-Lakh Capital Leaderboard",
                per_algo=False,
            ),
            mimetype="text/html",
        )

    @app.get("/api/leaderboard/backtests")
    def api_leaderboard_backtests():
        suite = (request.args.get("suite") or "all").strip().lower()
        return jsonify(load_backtest_snapshot(report_root="backtest_reports", suite=suite, limit=20))

    @app.get("/leaderboard/backtests")
    def leaderboard_backtests():
        suite = (request.args.get("suite") or "all").strip().lower()
        nav = (
            '<div class="chips" style="margin-bottom:14px">'
            '<a class="chip" href="/leaderboard/backtests?suite=all">All Backtests</a>'
            '<a class="chip" href="/leaderboard/backtests?suite=of">BT × Orderflow</a>'
            '<a class="chip" href="/leaderboard/backtests?suite=1lakh">BT × 1 Lakh</a>'
            '<a class="chip" href="/leaderboard/backtests?suite=clean">BT × Clean 1L (No Lookahead)</a>'
            '<a class="chip" href="/leaderboard/backtests?suite=10lakh">BT × 10 Lakh Full</a>'
            "</div>"
        )
        return Response(
            render_leaderboard_html(
                api_url=f"/api/leaderboard/backtests?suite={quote(suite)}",
                refresh_seconds=120,
                limit=20,
                title=f"NIFTY F&O — Backtest Results ({suite.upper()})",
                per_algo=False,
                extra_nav_html=nav,
            ),
            mimetype="text/html",
        )

    @app.get("/trades")
    def trades_page():
        """Trades page for one strategy; linked from each leaderboard row."""
        key = request.args.get("key", "")
        if not is_safe_key(key):
            return Response("Invalid strategy key", status=400, mimetype="text/plain")
        return Response(
            render_trades_html(
                api_url="/api/trades?key=" + quote(key),
                key=key,
                back_url="/leaderboard/top",
                refresh_seconds=30,
            ),
            mimetype="text/html",
        )

    @app.get("/api/trades")
    def trades_api():
        key = request.args.get("key", "")
        if not is_safe_key(key):
            return jsonify({"error": "invalid strategy key"}), 400
        engine = engines.get(key)
        if engine is None:
            return jsonify({"error": "unknown strategy"}), 404
        payload = build_trades_payload(
            engine.ledger.csv_path,
            key,
            starting_balance=engine.ledger.starting_balance,
        )
        if payload is None:
            return jsonify({"error": "no ledger for strategy"}), 404
        return jsonify(payload)

    @app.get("/paper-trades")
    def paper_trades():
        out = {name: eng.ledger.read_trades_csv() for name, eng in engines.items()}
        return jsonify(out)

    @app.get("/totp")
    def totp_page():
        status = _current_auth_status()
        return render_template_string(
            _MOBILE_TOTP_HTML,
            authenticated=status["authenticated"],
            secret_required=bool(_effective_totp_secret()),
            prefill_secret=request.args.get("secret", ""),
        )

    @app.get("/auth/status")
    def auth_status():
        return jsonify(_current_auth_status())

    @app.post("/auth/totp")
    def submit_totp():
        payload = request.get_json(silent=True) or {}
        if not _is_totp_authorized(payload):
            return jsonify({"error": "Unauthorized"}), 401
        raw_totp = (
            payload.get("totp")
            or payload.get("code")
            or payload.get("otp")
            or request.form.get("totp")
            or request.form.get("code")
            or request.form.get("otp")
            or ""
        )
        code = extract_totp_code(str(raw_totp))
        if not code or str(raw_totp).strip() != code:
            return jsonify({"error": "Invalid TOTP: expected exact 6-digit code"}), 400
        ok, status_code, detail = _authenticate_with_code(code, source="mobile_web")
        if not ok:
            return jsonify({"error": detail}), status_code
        return jsonify({"status": "authenticated", "saved_at": detail})

    @app.get("/webhook/whatsapp")
    def whatsapp_verify():
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        if mode == "subscribe" and (not whatsapp_verify_token or token == whatsapp_verify_token):
            return challenge, 200
        return jsonify({"error": "Forbidden"}), 403

    @app.post("/webhook/whatsapp")
    def whatsapp_inbound():
        payload = request.get_json(silent=True)
        sender, code, err = parse_whatsapp_inbound(
            json_payload=payload,
            form_data=request.form,
            allowed_from=whatsapp_allowed_from,
        )
        if err == "non_message_event":
            return jsonify({"status": "ignored", "reason": err}), 200
        if err == "unauthorized_sender":
            return jsonify({"error": "Unauthorized WhatsApp sender"}), 403
        if err or not code:
            return jsonify({"error": err or "No 6-digit TOTP found in message"}), 400
        ok, status_code, detail = _authenticate_with_code(code, source="whatsapp")
        if not ok:
            return jsonify({"error": detail}), status_code
        return jsonify({"status": "authenticated", "sender": sender, "saved_at": detail})

    return app
