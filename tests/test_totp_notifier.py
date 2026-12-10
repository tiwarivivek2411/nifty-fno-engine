from datetime import datetime
import json
import threading
import time
from unittest.mock import MagicMock

import pytest

from src.angel_client import AngelFNOClient
from src.totp_notifier import (
    TelegramTotpPoller,
    TotpNotificationConfig,
    TotpNotifier,
    extract_totp_code,
    parse_whatsapp_inbound,
    phone_matches,
    wait_for_remote_totp,
)
from src.webhook_server import create_webhook_app


def test_extract_totp_code_and_phone_matching():
    assert extract_totp_code("123456") == "123456"
    assert extract_totp_code("totp is 654321 please") == "654321"
    assert extract_totp_code("123 456") == "123456"
    assert extract_totp_code("123-456") == "123456"
    # Must NOT pull first 6 digits of a 10-digit phone number or 8-digit date
    assert extract_totp_code("9876543210") is None
    assert extract_totp_code("20261210") is None
    assert extract_totp_code("12345") is None
    assert extract_totp_code("") is None
    assert extract_totp_code(None) is None

    assert phone_matches("whatsapp:+919876543210", "9876543210")
    assert phone_matches("919876543210", "+91 98765-43210")
    assert not phone_matches("919999999999", "+919876543210")
    assert phone_matches("anything", "")


def test_parse_whatsapp_inbound_meta_and_twilio():
    # Meta Cloud API valid message
    meta_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {"from": "919876543210", "text": {"body": "OTP 445566"}}
                            ]
                        }
                    }
                ]
            }
        ]
    }
    sender, code, err = parse_whatsapp_inbound(
        json_payload=meta_payload, allowed_from="+919876543210"
    )
    assert err is None
    assert sender == "919876543210"
    assert code == "445566"

    # Meta delivery status callback -> non_message_event
    status_payload = {
        "entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1"}]}}]}]
    }
    _, _, err2 = parse_whatsapp_inbound(json_payload=status_payload)
    assert err2 == "non_message_event"

    # Twilio form payload unauthorized sender
    _, _, err3 = parse_whatsapp_inbound(
        form_data={"From": "whatsapp:+911111111111", "Body": "123456"},
        allowed_from="+919876543210",
    )
    assert err3 == "unauthorized_sender"

    # Twilio valid sender without 6-digit code
    _, _, err4 = parse_whatsapp_inbound(
        form_data={"From": "whatsapp:+919876543210", "Body": "hello"},
        allowed_from="+919876543210",
    )
    assert err4 == "no_totp_found"


def test_totp_notifier_dispatches_all_channels_and_isolates_failures():
    class FakeResp:
        def __init__(self, status_code=200):
            self.status_code = status_code

    calls = []

    class FakeHttp:
        def get(self, url, **kwargs):
            calls.append(("GET", url, kwargs))
            if "callmebot" in url:
                raise RuntimeError("CallMeBot temporary timeout")
            return FakeResp(200)

        def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs))
            return FakeResp(200)

    smtp_sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            pass

        def login(self, user, pwd):
            pass

        def send_message(self, msg):
            smtp_sent.append((msg["To"], msg["Subject"]))

    cfg = TotpNotificationConfig(
        public_url="https://my-mac.example.com",
        whatsapp_callmebot_phone="+919876543210",
        whatsapp_callmebot_apikey="cb_key",
        whatsapp_cloud_token="wa_tok",
        whatsapp_phone_number_id="1001",
        whatsapp_to="919876543210",
        twilio_account_sid="AC123",
        twilio_auth_token="tw_tok",
        twilio_whatsapp_from="+14155238886",
        twilio_whatsapp_to="+919876543210",
        telegram_bot_token="tg_tok",
        telegram_chat_id="12345",
        ntfy_topic="my-secret-topic",
        notify_webhook_url="https://hooks.example.com/notify",
        smtp_user="me@gmail.com",
        smtp_pass="app_pass",
        notify_email_to="me@gmail.com",
    )
    notifier = TotpNotifier(config=cfg, http_client=FakeHttp(), smtp_factory=FakeSMTP)
    results = notifier.send_morning_prompt(client_code="DDVU070")

    # Failure in callmebot must NOT prevent the remaining 6 channels from succeeding
    assert results["whatsapp_callmebot"]["ok"] is False
    assert results["whatsapp_cloud"]["ok"] is True
    assert results["twilio_whatsapp"]["ok"] is True
    assert results["telegram"]["ok"] is True
    assert results["ntfy"]["ok"] is True
    assert results["webhook"]["ok"] is True
    assert results["email"]["ok"] is True
    assert smtp_sent and smtp_sent[0][0] == "me@gmail.com"
    assert any(
        u.endswith("/my-secret-topic") and "Actions" in kw.get("headers", {})
        for m, u, kw in calls
        if m == "POST"
    )


def test_telegram_totp_poller_filters_chat_and_stale_messages():
    now_epoch = time.time()
    fake_updates = {
        "ok": True,
        "result": [
            # Unauthorized chat_id -> ignored
            {
                "update_id": 1,
                "message": {"chat": {"id": 999999}, "date": now_epoch, "text": "111111"},
            },
            # Stale message from yesterday -> ignored
            {
                "update_id": 2,
                "message": {"chat": {"id": 555}, "date": now_epoch - 3600, "text": "222222"},
            },
            # Valid fresh message from authorized user -> accepted
            {
                "update_id": 3,
                "message": {"chat": {"id": 555}, "date": now_epoch, "text": "334455"},
            },
        ],
    }
    sent_replies = []

    class FakeHttp:
        def get(self, url, **kwargs):
            r = MagicMock()
            r.json.return_value = fake_updates
            return r

        def post(self, url, json=None, **kwargs):
            sent_replies.append(json)
            return MagicMock(status_code=200)

    received = []

    def on_totp(code, source):
        received.append((code, source))
        return True, "OK"

    poller = TelegramTotpPoller(
        bot_token="tg_tok",
        allowed_chat_id="555",
        on_totp=on_totp,
        http_client=FakeHttp(),
        ignore_older_than_epoch=now_epoch - 60,
    )
    assert poller.poll_once() is True
    assert received == [("334455", "telegram")]
    assert poller._offset == 4
    assert len(sent_replies) == 1
    assert "verified" in sent_replies[0]["text"].lower()


def test_webhook_server_mobile_totp_and_whatsapp_endpoints(tmp_path):
    mock_smart = MagicMock()
    mock_smart.generateSession.return_value = {
        "status": True,
        "data": {
            "jwtToken": "jwt_phone",
            "refreshToken": "ref_phone",
            "feedToken": "feed_phone",
        },
    }
    tokens_file = str(tmp_path / "tokens.json")
    client = AngelFNOClient(
        api_key="k",
        client_code="DDVU070",
        password="mpin",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )
    totp_event = threading.Event()
    app = create_webhook_app(
        engines={},
        webhook_secret="sec_99",
        angel_client=client,
        totp_event=totp_event,
        tokens_path=tokens_file,
        whatsapp_verify_token="wa_verify_1",
        whatsapp_allowed_from="+919876543210",
    )
    web = app.test_client()

    # 1. Initially unauthenticated
    r_status = web.get("/auth/status")
    assert r_status.status_code == 200
    assert r_status.get_json()["authenticated"] is False

    # 2. Mobile HTML page renders cleanly
    r_page = web.get("/totp")
    assert r_page.status_code == 200
    assert b"6-Digit Angel One TOTP" in r_page.data

    # 3. Secret required on POST /auth/totp
    r_unauth = web.post("/auth/totp", json={"totp": "123456"})
    assert r_unauth.status_code == 401

    # 4. Invalid TOTP rejected with 400
    r_bad = web.post(
        "/auth/totp",
        json={"totp": "12ab"},
        headers={"X-Webhook-Secret": "sec_99"},
    )
    assert r_bad.status_code == 400

    # 5. Valid TOTP authenticates Angel client, caches tokens.json, and sets totp_event
    r_ok = web.post(
        "/auth/totp",
        json={"totp": "123456"},
        headers={"X-Webhook-Secret": "sec_99"},
    )
    assert r_ok.status_code == 200
    assert r_ok.get_json()["status"] == "authenticated"
    assert totp_event.is_set()
    assert client.auth_token == "jwt_phone"

    r_status2 = web.get("/auth/status")
    st2 = r_status2.get_json()
    assert st2["authenticated"] is True
    assert st2["masked_client_code"] == "DD***70"

    # 6. WhatsApp webhook verification + inbound Meta/Twilio TOTP
    r_verify_bad = web.get("/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=abc")
    assert r_verify_bad.status_code == 403
    r_verify_ok = web.get("/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=wa_verify_1&hub.challenge=xyz123")
    assert r_verify_ok.status_code == 200
    assert r_verify_ok.data == b"xyz123"

    r_wa_unauth = web.post(
        "/webhook/whatsapp",
        data={"From": "whatsapp:+911234500000", "Body": "998877"},
    )
    assert r_wa_unauth.status_code == 403

    totp_event.clear()
    r_wa_ok = web.post(
        "/webhook/whatsapp",
        data={"From": "whatsapp:+919876543210", "Body": "totp 998877"},
    )
    assert r_wa_ok.status_code == 200
    assert totp_event.is_set()
    mock_smart.generateSession.assert_called_with("DDVU070", "mpin", "998877")


def test_wait_for_remote_totp_wakes_on_event_or_external_tokens_and_times_out(tmp_path):
    mock_smart = MagicMock()
    tokens_file = str(tmp_path / "tokens_wait.json")
    client = AngelFNOClient(
        api_key="k",
        client_code="c",
        password="p",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )

    # 1. Timeout when nothing arrives
    assert (
        wait_for_remote_totp(
            angel_client=client,
            notifier=TotpNotifier(TotpNotificationConfig()),
            timeout_seconds=0.1,
            poll_interval=0.05,
            notify=False,
            enable_telegram_poller=False,
        )
        is False
    )

    # 2. Wakes up when external process writes tokens.json
    def write_later():
        time.sleep(0.08)
        with open(tokens_file, "w") as f:
            json.dump(
                {
                    "jwtToken": "ext_jwt",
                    "feedToken": "ext_feed",
                    "savedAt": datetime.now().isoformat(),
                },
                f,
            )

    t = threading.Thread(target=write_later, daemon=True)
    t.start()
    assert (
        wait_for_remote_totp(
            angel_client=client,
            notifier=TotpNotifier(TotpNotificationConfig()),
            timeout_seconds=1.5,
            poll_interval=0.05,
            notify=False,
            enable_telegram_poller=False,
        )
        is True
    )
    assert client.auth_token == "ext_jwt"


def test_telegram_poller_keeps_running_on_failed_totp_and_web_returns_401(tmp_path):
    now_epoch = time.time()
    sent_replies = []

    class FakeHttp:
        def get(self, url, **kwargs):
            r = MagicMock()
            r.json.return_value = {
                "ok": True,
                "result": [
                    {
                        "update_id": 10,
                        "message": {"chat": {"id": 77}, "date": now_epoch, "text": "000000"},
                    }
                ],
            }
            return r

        def post(self, url, json=None, **kwargs):
            sent_replies.append(json)
            return MagicMock(status_code=200)

    poller = TelegramTotpPoller(
        bot_token="tg",
        allowed_chat_id="77",
        on_totp=lambda code, src: (False, "Invalid TOTP"),
        http_client=FakeHttp(),
        ignore_older_than_epoch=now_epoch - 60,
    )
    assert poller.poll_once() is False
    assert not poller._stop_event.is_set()
    assert sent_replies and "failed" in sent_replies[0]["text"].lower()

    mock_smart = MagicMock()
    mock_smart.generateSession.return_value = {"status": False, "message": "Invalid totp"}
    client = AngelFNOClient(
        api_key="k",
        client_code="DDVU070",
        password="mpin",
        tokens_path=str(tmp_path / "bad_tok.json"),
        smart_api_factory=lambda _: mock_smart,
    )
    app = create_webhook_app(engines={}, angel_client=client, tokens_path=str(tmp_path / "bad_tok.json"))
    r = app.test_client().post("/auth/totp", json={"totp": "000000"})
    assert r.status_code == 401
    assert "Invalid totp" in r.get_json()["error"]


def test_cli_totp_notify_mode_isolated(tmp_path, monkeypatch, capsys):
    import main as app_main

    monkeypatch.setattr(app_main, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    with open("/Users/nileshtiwari/.gemini/antigravity/scratch/nifty-fno-engine/config/default_config.json") as src_f:
        (tmp_path / "config" / "default_config.json").write_text(src_f.read())

    monkeypatch.setenv("ANGEL_API_KEY", "k")
    monkeypatch.setenv("ANGEL_CLIENT_CODE", "DDVU070")
    monkeypatch.setenv("ANGEL_PASSWORD", "mpin")
    monkeypatch.setenv("NTFY_TOPIC", "test-topic")

    posted = []
    monkeypatch.setattr(
        "src.totp_notifier.requests.post",
        lambda url, **kw: posted.append((url, kw)) or MagicMock(status_code=200),
    )
    monkeypatch.setattr("sys.argv", ["main.py", "--mode", "totp-notify"])
    app_main.main()
    out = capsys.readouterr().out
    assert "Morning TOTP notification dispatch" in out
    assert posted and posted[0][0].endswith("/test-topic")


def test_review_fixes_totp_extraction_callmebot_error_and_whatsapp_allowlist():
    assert extract_totp_code("TOTP: 123 456") == "123456"
    assert extract_totp_code("otp 654-321 please") == "654321"
    assert extract_totp_code("call 9876543210") is None

    cfg = TotpNotificationConfig(
        whatsapp_callmebot_phone="+919876543210",
        whatsapp_callmebot_apikey="bad_key",
        whatsapp_to="919876543210",
    )
    assert cfg.effective_whatsapp_allowed_from() == "919876543210,+919876543210"

    class FakeErrResp:
        status_code = 200
        text = "ERROR: APIKey is invalid"

    class FakeHttp:
        def get(self, url, **kwargs):
            return FakeErrResp()

    notifier = TotpNotifier(config=cfg, http_client=FakeHttp())
    res = notifier.send_morning_prompt(client_code="DDVU070")
    assert res["whatsapp_callmebot"]["ok"] is False
    assert "APIKey" in res["whatsapp_callmebot"]["error"]


def test_telegram_poller_fail_closed_stop_race_and_help_reply():
    now_epoch = time.time()
    sent_replies = []

    class FakeHttp:
        def __init__(self, updates):
            self._updates = updates

        def get(self, url, **kwargs):
            r = MagicMock()
            r.json.return_value = {"ok": True, "result": self._updates}
            return r

        def post(self, url, json=None, **kwargs):
            sent_replies.append(json)
            return MagicMock(status_code=200)

    # 1. Empty allowed_chat_id must fail closed (reject everyone)
    called = []
    poller_open = TelegramTotpPoller(
        bot_token="tg",
        allowed_chat_id="",
        on_totp=lambda c, s: (called.append((c, s)), (True, "ok"))[1],
        http_client=FakeHttp(
            [{"update_id": 1, "message": {"chat": {"id": 555}, "date": now_epoch, "text": "123456"}}]
        ),
        ignore_older_than_epoch=now_epoch - 60,
    )
    assert poller_open.poll_once() is False
    assert called == []

    # 2. Stopped poller must not process updates returned from an in-flight poll
    poller_stopped = TelegramTotpPoller(
        bot_token="tg",
        allowed_chat_id="555",
        on_totp=lambda c, s: (called.append((c, s)), (True, "ok"))[1],
        http_client=FakeHttp(
            [{"update_id": 2, "message": {"chat": {"id": 555}, "date": now_epoch, "text": "123456"}}]
        ),
        ignore_older_than_epoch=now_epoch - 60,
    )
    poller_stopped._stop_event.set()
    assert poller_stopped.poll_once() is False
    assert called == []

    # 3. Authorized user sending /start gets helpful guidance reply
    poller_help = TelegramTotpPoller(
        bot_token="tg",
        allowed_chat_id="555",
        on_totp=lambda c, s: (True, "ok"),
        http_client=FakeHttp(
            [{"update_id": 3, "message": {"chat": {"id": 555}, "date": now_epoch, "text": "/start"}}]
        ),
        ignore_older_than_epoch=now_epoch - 60,
    )
    assert poller_help.poll_once() is False
    assert len(sent_replies) == 1
    assert "6-digit" in sent_replies[0]["text"]


def test_wait_for_remote_totp_ignore_cached_tokens(tmp_path):
    mock_smart = MagicMock()
    tokens_file = str(tmp_path / "tokens_force.json")
    # Pre-existing token from earlier today (10 seconds ago)
    with open(tokens_file, "w") as f:
        json.dump(
            {
                "jwtToken": "old_today_jwt",
                "feedToken": "f1",
                "savedAt": datetime.fromtimestamp(time.time() - 10).isoformat(),
            },
            f,
        )

    client = AngelFNOClient(
        api_key="k",
        client_code="DDVU070",
        password="mpin",
        tokens_path=tokens_file,
        smart_api_factory=lambda _: mock_smart,
    )

    # With ignore_cached_tokens=True and no new token, must time out instead of reusing old_today_jwt
    assert (
        wait_for_remote_totp(
            angel_client=client,
            notifier=TotpNotifier(TotpNotificationConfig()),
            timeout_seconds=0.12,
            poll_interval=0.04,
            notify=False,
            enable_telegram_poller=False,
            ignore_cached_tokens=True,
        )
        is False
    )

    # Now write a fresh token AFTER wait_for_remote_totp begins
    def write_fresh():
        time.sleep(0.08)
        with open(tokens_file, "w") as f:
            json.dump(
                {
                    "jwtToken": "fresh_today_jwt",
                    "feedToken": "f2",
                    "savedAt": datetime.now().isoformat(),
                },
                f,
            )

    t = threading.Thread(target=write_fresh, daemon=True)
    t.start()
    assert (
        wait_for_remote_totp(
            angel_client=client,
            notifier=TotpNotifier(TotpNotificationConfig()),
            timeout_seconds=1.5,
            poll_interval=0.04,
            notify=False,
            enable_telegram_poller=False,
            ignore_cached_tokens=True,
        )
        is True
    )
    assert client.auth_token == "fresh_today_jwt"


def test_cli_totp_listen_real_http_and_port_conflict_warning(tmp_path, monkeypatch, capsys):
    import socket
    import urllib.request
    import main as app_main

    monkeypatch.setattr(app_main, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    with open("/Users/nileshtiwari/.gemini/antigravity/scratch/nifty-fno-engine/config/default_config.json") as src_f:
        (tmp_path / "config" / "default_config.json").write_text(src_f.read())

    # Pick a free ephemeral port
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    # Pre-bind a busy port to verify graceful warning without crash
    busy_sock = socket.socket()
    busy_sock.bind(("127.0.0.1", 0))
    busy_sock.listen(1)
    busy_port = busy_sock.getsockname()[1]

    try:
        mock_smart = MagicMock()
        mock_smart.generateSession.return_value = {
            "status": True,
            "data": {"jwtToken": "cli_jwt", "refreshToken": "r1", "feedToken": "f1"},
        }
        monkeypatch.setattr(
            app_main,
            "build_unauthenticated_angel_client_from_env",
            lambda **kw: AngelFNOClient(
                api_key="k",
                client_code="DDVU070",
                password="mpin",
                tokens_path=str(tmp_path / "tokens.json"),
                smart_api_factory=lambda _: mock_smart,
            ),
        )

        # 1. Busy port logs warning and exits via timeout cleanly (no daemon traceback)
        monkeypatch.setattr(
            "sys.argv",
            [
                "main.py",
                "--mode",
                "totp-listen",
                "--no-notify-totp",
                "--host",
                "127.0.0.1",
                "--port",
                str(busy_port),
                "--totp-timeout",
                "1",
            ],
        )
        # Override poll interval fast via wait_for_remote_totp timeout
        with pytest.raises(SystemExit):
            app_main.main()
        out_busy = capsys.readouterr().out
        assert "Warning: could not bind" in out_busy

        # 2. Free port actually serves GET /totp and POST /auth/totp over real TCP loopback
        def submit_via_http():
            for _ in range(30):
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{free_port}/auth/totp",
                        data=json.dumps({"totp": "246810"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            return
                except Exception:
                    time.sleep(0.05)

        t = threading.Thread(target=submit_via_http, daemon=True)
        t.start()
        monkeypatch.setattr(
            "sys.argv",
            [
                "main.py",
                "--mode",
                "totp-listen",
                "--no-notify-totp",
                "--host",
                "127.0.0.1",
                "--port",
                str(free_port),
                "--totp-timeout",
                "5",
            ],
        )
        app_main.main()
        out_ok = capsys.readouterr().out
        assert "Angel One TOTP authenticated" in out_ok
        mock_smart.generateSession.assert_called_with("DDVU070", "mpin", "246810")
    finally:
        busy_sock.close()


def test_cli_live_wait_for_totp_overrides_totp_secret_and_respects_force_login(tmp_path, monkeypatch):
    import main as app_main

    monkeypatch.setattr(app_main, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    with open("/Users/nileshtiwari/.gemini/antigravity/scratch/nifty-fno-engine/config/default_config.json") as src_f:
        (tmp_path / "config" / "default_config.json").write_text(src_f.read())

    # Pre-existing today's tokens.json
    tokens_file = tmp_path / "tokens.json"
    tokens_file.write_text(json.dumps({"jwtToken": "old_jwt", "feedToken": "f1", "savedAt": datetime.now().isoformat()}))

    mock_smart = MagicMock()
    monkeypatch.setattr(
        app_main,
        "build_unauthenticated_angel_client_from_env",
        lambda **kw: AngelFNOClient(
            api_key="k",
            client_code="DDVU070",
            password="mpin",
            totp_secret="JBSWY3DPEHPK3PXP",
            tokens_path=str(tokens_file),
            smart_api_factory=lambda _: mock_smart,
        ),
    )
    monkeypatch.setattr(app_main.NiftyUniverse, "load_scrip_master", lambda self, download=True: None)
    monkeypatch.setattr(app_main, "build_engines_from_args", lambda *a, **kw: {})

    wait_calls = []

    def fake_wait(**kwargs):
        wait_calls.append(kwargs)
        return False

    monkeypatch.setattr(app_main, "wait_for_remote_totp", fake_wait)
    monkeypatch.setattr(
        "sys.argv",
        [
            "main.py",
            "--mode",
            "live",
            "--wait-for-totp",
            "--force-login",
            "--no-status-server",
            "--totp-timeout",
            "1",
        ],
    )
    with pytest.raises(SystemExit):
        app_main.main()
    assert len(wait_calls) == 1
    assert wait_calls[0]["ignore_cached_tokens"] is True
    mock_smart.generateSession.assert_not_called()


def test_sinch_conversation_api_outbound_and_inbound_parsing():
    mock_http = MagicMock()
    tok_resp = MagicMock(status_code=200)
    tok_resp.json.return_value = {"access_token": "sinch_tok_123"}
    send_resp = MagicMock(status_code=200)
    send_resp.json.return_value = {"message_id": "msg_999"}
    mock_http.post.side_effect = [tok_resp, send_resp]

    cfg = TotpNotificationConfig(
        sinch_project_id="proj_1",
        sinch_key_id="kid_1",
        sinch_key_secret="ksec_1",
        sinch_app_id="app_1",
        sinch_region="us",
        sinch_to_phone="8920952855",
        sinch_channels="WHATSAPP,SMS",
    )
    notifier = TotpNotifier(cfg, http_client=mock_http)
    assert "sinch" in notifier.configured_channels()
    res = notifier.send_morning_prompt(client_code="DDVU070")
    assert res["sinch"]["ok"] is True
    assert mock_http.post.call_count == 2
    send_call = mock_http.post.call_args_list[1]
    assert "us.conversation.api.sinch.com/v1/projects/proj_1/messages:send" in send_call.args[0]
    identities = send_call.kwargs["json"]["recipient"]["identified_by"]["channel_identities"]
    assert identities == [
        {"channel": "WHATSAPP", "identity": "8920952855"},
        {"channel": "SMS", "identity": "+918920952855"},
    ]

    # Inbound Sinch Conversation webhook payload
    sinch_inbound = {
        "message": {
            "channel_identity": {"channel": "WHATSAPP", "identity": "918920952855"},
            "contact_message": {"text_message": {"text": "TOTP 482910"}},
        }
    }
    sender, code, err = parse_whatsapp_inbound(
        json_payload=sinch_inbound,
        allowed_from=cfg.effective_whatsapp_allowed_from(),
    )
    assert err is None
    assert code == "482910"
    assert sender == "918920952855"



