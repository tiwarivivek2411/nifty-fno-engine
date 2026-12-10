from datetime import datetime, timedelta
import json
from unittest.mock import MagicMock
import pyotp
import pytest

from src.angel_client import AngelFNOClient


def test_totp_login_explicit_and_interactive_and_pyotp(tmp_path):
    mock_smart = MagicMock()
    mock_smart.generateSession.return_value = {
        "status": True,
        "data": {
            "jwtToken": "jwt_abc",
            "refreshToken": "ref_xyz",
            "feedToken": "feed_123",
        },
    }

    tokens_file = str(tmp_path / "tokens.json")
    client = AngelFNOClient(
        api_key="key123",
        client_code="DDVU070",
        password="mpin",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )

    # 1. Explicit 6-digit TOTP passed by user
    assert client.login_with_totp(totp_code="123456", use_cached_tokens=False)
    mock_smart.generateSession.assert_called_with("DDVU070", "mpin", "123456")

    # 2. Interactive prompt fallback when TOTP_SECRET not set
    client2 = AngelFNOClient(
        api_key="key123",
        client_code="DDVU070",
        password="mpin",
        tokens_path=str(tmp_path / "tokens2.json"),
        smart_api_factory=lambda _: mock_smart,
    )
    assert client2.login_with_totp(use_cached_tokens=False, prompt_fn=lambda _: "654321")
    mock_smart.generateSession.assert_called_with("DDVU070", "mpin", "654321")

    # 3. Auto-generated via pyotp secret
    secret = pyotp.random_base32()
    client3 = AngelFNOClient(
        api_key="key123",
        client_code="DDVU070",
        password="mpin",
        totp_secret=secret,
        tokens_path=str(tmp_path / "tokens3.json"),
        smart_api_factory=lambda _: mock_smart,
    )
    code = client3.resolve_totp()
    assert code.isdigit() and len(code) == 6

    # 4. Cached tokens reload without calling generateSession again
    mock_smart.reset_mock()
    client_reload = AngelFNOClient(
        api_key="key123",
        client_code="DDVU070",
        password="mpin",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )
    assert client_reload.login_with_totp(use_cached_tokens=True)
    mock_smart.generateSession.assert_not_called()
    assert client_reload.auth_token == "jwt_abc"


def test_invalid_totp_and_non_nifty_ltp_rejected(tmp_path):
    mock_smart = MagicMock()
    client = AngelFNOClient(
        api_key="k",
        client_code="c",
        password="p",
        tokens_path=str(tmp_path / "t.json"),
        smart_api_factory=lambda _: mock_smart,
    )
    with pytest.raises(ValueError):
        client.resolve_totp(totp_code="12ab")

    with pytest.raises(ValueError):
        client.get_ltp("NFO", "BANKNIFTY27MAR2550000CE", "99999")


def test_explicit_totp_overrides_cached_tokens_and_stale_tokens_rejected(tmp_path):
    mock_smart = MagicMock()
    mock_smart.generateSession.return_value = {
        "status": True,
        "data": {"jwtToken": "fresh_jwt", "refreshToken": "r2", "feedToken": "f2"},
    }
    tokens_file = str(tmp_path / "tokens.json")
    # Write a cached token from yesterday
    yesterday = (datetime.now() - timedelta(days=1)).isoformat()
    with open(tokens_file, "w") as f:
        json.dump({"jwtToken": "stale_jwt", "feedToken": "f1", "savedAt": yesterday}, f)

    client = AngelFNOClient(
        api_key="k",
        client_code="c",
        password="p",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )
    # Yesterday's token must be rejected even with use_cached_tokens=True
    assert not client.load_tokens()

    # Write a fresh today token, then pass explicit totp_code -> must still call generateSession!
    with open(tokens_file, "w") as f:
        json.dump({"jwtToken": "today_jwt", "feedToken": "f1", "savedAt": datetime.now().isoformat()}, f)

    assert client.login_with_totp(totp_code="112233", use_cached_tokens=True)
    mock_smart.generateSession.assert_called_once_with("c", "p", "112233")
    assert client.auth_token == "fresh_jwt"
