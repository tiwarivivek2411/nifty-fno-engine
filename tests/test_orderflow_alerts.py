from unittest.mock import MagicMock

from src.orderflow_alerts import OrderflowTelegramNotifier


def test_orderflow_notifier_dedup_and_formatting():
    mock_http = MagicMock()
    notifier = OrderflowTelegramNotifier(
        bot_token="123:TEST_TOKEN",
        chat_id="861633307",
        http=mock_http,
        async_send=False,
    )
    assert notifier.enabled is True

    candle = {
        "timestamp": "2026-12-24 11:30:00",
        "close": 25850.25,
        "delta": 420.0,
        "imbalance": 0.48,
        "oi_delta": 1200.0,
    }
    res = {"timestamp": "2026-12-24 11:30:00", "spot": 25850.25, "algo": "CVD_Divergence_5_14", "bias": "BULLISH"}

    # Non-orderflow algo -> ignored
    assert (
        notifier.maybe_notify_from_candle_result(
            "supertrend__PLAIN_OPTION_BUY__FIXED_15X__5m__INCLUDE_0DTE__ATM",
            "5m",
            candle,
            res,
        )
        is False
    )
    assert mock_http.post.call_count == 0

    # First orderflow variant -> sends 1 Telegram message
    assert (
        notifier.maybe_notify_from_candle_result(
            "cvd_divergence__PLAIN_OPTION_BUY__FIXED_15X__5m__INCLUDE_0DTE__ATM",
            "5m",
            candle,
            res,
        )
        is True
    )
    # Second variant of same (algo, tf, ts, bias) -> deduplicated
    assert (
        notifier.maybe_notify_from_candle_result(
            "cvd_divergence__HEDGED_OPTION_BUY__SL20_TP50__5m__NO_0DTE__OTM",
            "5m",
            candle,
            res,
        )
        is False
    )
    assert mock_http.post.call_count == 1
    payload = mock_http.post.call_args.kwargs["json"]
    assert payload["chat_id"] == "861633307"
    assert "BULLISH" in payload["text"]
    assert "CVD_Divergence_5_14" in payload["text"]
    assert "25850.25" in payload["text"]
    assert "+48.0%" in payload["text"]
