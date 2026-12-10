from datetime import datetime
from unittest.mock import MagicMock

from src.data_feed import AngelNiftyWebSocketFeed, NiftyTickToCandleAggregator
from src.nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse


def test_tick_to_candle_aggregator_rollover():
    emitted = []
    agg = NiftyTickToCandleAggregator(interval="FIVE_MINUTE", on_candle=emitted.append)

    agg.process_tick(24000.0, volume=10, ts=datetime(2025, 3, 24, 9, 15, 5))
    agg.process_tick(24020.0, volume=15, ts=datetime(2025, 3, 24, 9, 17, 10))
    agg.process_tick(23990.0, volume=5, ts=datetime(2025, 3, 24, 9, 19, 50))
    assert len(emitted) == 0

    # Roll into 09:20 bucket -> emits 09:15 candle
    agg.process_tick(24010.0, volume=8, ts=datetime(2025, 3, 24, 9, 20, 1))
    assert len(emitted) == 1
    c = emitted[0]
    assert c["timestamp"] == "2025-03-24 09:15:00"
    assert c["open"] == 24000.0
    assert c["high"] == 24020.0
    assert c["low"] == 23990.0
    assert c["close"] == 23990.0
    assert c["volume"] == 30.0


def test_angel_websocket_feed_nifty_only_and_webhook_relay():
    universe = NiftyUniverse()
    universe.load_from_records(
        [
            {
                "token": "44001",
                "symbol": "NIFTY27MAR2524000CE",
                "name": "NIFTY",
                "expiry": "27MAR2025",
                "strike": "2400000.00",
                "lotsize": "75",
                "instrumenttype": "OPTIDX",
                "exch_seg": "NFO",
            },
            {
                "token": "99999",
                "symbol": "BANKNIFTY27MAR2550000CE",
                "name": "BANKNIFTY",
                "expiry": "27MAR2025",
                "strike": "5000000.00",
                "lotsize": "15",
                "instrumenttype": "OPTIDX",
                "exch_seg": "NFO",
            },
        ]
    )

    mock_client = MagicMock()
    mock_ws = MagicMock()
    mock_client.create_websocket.return_value = mock_ws

    spot_ticks = []
    fno_ticks = []
    mock_dispatcher = MagicMock()

    feed = AngelNiftyWebSocketFeed(
        angel_client=mock_client,
        universe=universe,
        fno_tokens=["44001", "99999"],  # 99999 (BANKNIFTY) must be filtered out!
        on_spot_tick=lambda ltp, raw: spot_ticks.append(ltp),
        on_fno_tick=lambda sym, ltp, raw: fno_ticks.append((sym, ltp)),
        webhook_dispatcher=mock_dispatcher,
    )
    assert feed.fno_tokens == ["44001"]
    feed.ws = mock_ws
    feed._on_open(mock_ws)
    mock_ws.subscribe.assert_called_once()

    # Spot tick (paise -> INR)
    feed._on_data(mock_ws, {"token": NIFTY_SPOT_TOKEN, "last_traded_price": 2401550})
    assert spot_ticks == [24015.5]

    # Option tick
    feed._on_data(mock_ws, {"token": "44001", "last_traded_price": 15225})
    assert fno_ticks == [("NIFTY27MAR2524000CE", 152.25)]
    assert mock_dispatcher.send.call_count == 2

    # Ignored non-universe token
    feed._on_data(mock_ws, {"token": "99999", "last_traded_price": 50000})
    assert len(fno_ticks) == 1
