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
            "jwtToken": "Bearer jwt_abc",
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


def test_browser_login_and_force_totp_prompt_and_equity_repo_env_aliases(tmp_path, monkeypatch):
    mock_smart = MagicMock()
    mock_smart.generateSession.return_value = {
        "status": True,
        "data": {"jwtToken": "prompt_jwt", "refreshToken": "r3", "feedToken": "f3"},
    }
    tokens_file = str(tmp_path / "tokens_browser.json")
    secret = pyotp.random_base32()
    client = AngelFNOClient(
        api_key="k_browser",
        client_code="DDVU070",
        password="mpin",
        totp_secret=secret,
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )

    # force_prompt=True must prompt user even when totp_secret is configured
    assert client.login(
        method="totp",
        use_cached_tokens=False,
        force_totp_prompt=True,
        prompt_fn=lambda _: "778899",
    )
    mock_smart.generateSession.assert_called_once_with("DDVU070", "mpin", "778899")

    # Browser login extracts tokens from redirected URL and saves tokens.json
    client_b = AngelFNOClient(
        api_key="k_browser",
        client_code="DDVU070",
        tokens_path=str(tmp_path / "tokens_pub.json"),
        smart_api_factory=lambda _: mock_smart,
    )
    redirect = "http://localhost/?auth_token=b_jwt&feed_token=b_feed&refresh_token=b_ref"
    assert client_b.login_via_browser(
        use_cached_tokens=False,
        url_input_fn=lambda _: redirect,
        open_browser=False,
    )
    assert client_b.auth_token == "b_jwt"
    assert client_b.feed_token == "b_feed"

    # Equity repo env aliases (SMART_API_KEY, CLIENT_CODE, CLIENT_PASSWORD, TOTP_SECRET)
    import main as app_main

    monkeypatch.setattr(app_main, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.delenv("ANGEL_API_KEY", raising=False)
    monkeypatch.delenv("ANGEL_CLIENT_CODE", raising=False)
    monkeypatch.delenv("ANGEL_PASSWORD", raising=False)
    monkeypatch.delenv("ANGEL_TOTP_SECRET", raising=False)
    monkeypatch.setenv("SMART_API_KEY", "smart_k")
    monkeypatch.setenv("CLIENT_CODE", "DDVU070")
    monkeypatch.setenv("CLIENT_PASSWORD", "pass123")
    monkeypatch.setenv("TOTP_SECRET", "JBSWY3DPEHPK3PXP")
    creds = app_main.load_angel_credentials(cred_config_path=str(tmp_path / "missing.json"))
    assert creds == {
        "api_key": "smart_k",
        "client_code": "DDVU070",
        "password": "pass123",
        "totp_secret": "JBSWY3DPEHPK3PXP",
    }
