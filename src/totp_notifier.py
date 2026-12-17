from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
import os
import platform
import re
import smtplib
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import requests


def extract_totp_code(text: Optional[str]) -> Optional[str]:
    """
    Extracts a 6-digit TOTP from a user reply (e.g. '123456', 'totp 123456', '123 456', 'TOTP: 123-456').
    Avoids matching partial digits inside phone numbers or longer IDs.
    """
    if not text or not isinstance(text, str):
        return None
    cleaned = text.strip()
    match = re.search(r"(?<!\d)(\d{6})(?!\d)", cleaned)
    if match:
        return match.group(1)
    sep_match = re.search(r"(?<!\d)(\d{3}[\s\-]+\d{3})(?!\d)", cleaned)
    if sep_match:
        return re.sub(r"[\s\-]+", "", sep_match.group(1))
    return None


def normalize_phone(raw: Optional[str]) -> str:
    if not raw:
        return ""
    return re.sub(r"\D", "", str(raw))


def phone_matches(sender: Optional[str], allowed_csv: str) -> bool:
    """
    Checks whether `sender` matches any comma-separated phone number in `allowed_csv`.
    If `allowed_csv` is blank, any sender is permitted.
    Matches exact digits or last 10 digits (for +91 vs local 10-digit formats).
    """
    if not allowed_csv or not allowed_csv.strip():
        return True
    s_digits = normalize_phone(sender)
    if not s_digits:
        return False
    for entry in allowed_csv.split(","):
        a_digits = normalize_phone(entry)
        if not a_digits:
            continue
        if s_digits == a_digits:
            return True
        if len(s_digits) >= 10 and len(a_digits) >= 10 and s_digits[-10:] == a_digits[-10:]:
            return True
    return False


def parse_whatsapp_inbound(
    json_payload: Optional[dict] = None,
    form_data: Optional[dict] = None,
    allowed_from: str = "",
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Parses Meta WhatsApp Cloud API JSON, Twilio WhatsApp form-encoded data, or
    simple generic JSON (`{"from": ..., "body": ...}`).
    Returns `(sender, totp_code, error_reason)`.
    """
    sender: Optional[str] = None
    body: Optional[str] = None

    if form_data and ("Body" in form_data or "From" in form_data):
        sender = str(form_data.get("From", "")).strip()
        body = str(form_data.get("Body", "")).strip()
    elif isinstance(json_payload, dict) and json_payload:
        if "message" in json_payload and isinstance(json_payload["message"], dict):
            msg_obj = json_payload["message"]
            ch_id = msg_obj.get("channel_identity") or {}
            sender = str(ch_id.get("identity") or "").strip()
            cm = msg_obj.get("contact_message") or {}
            tm = cm.get("text_message") or {}
            body = str(tm.get("text") or "").strip()
        elif "entry" in json_payload:
            entries = json_payload.get("entry") or []
            for entry in entries:
                for change in entry.get("changes") or []:
                    value = change.get("value") or {}
                    messages = value.get("messages") or []
                    if messages:
                        msg = messages[0]
                        sender = str(msg.get("from", "")).strip()
                        text_obj = msg.get("text") or {}
                        btn_obj = msg.get("button") or {}
                        body = str(text_obj.get("body") or btn_obj.get("text") or "").strip()
                        break
                if sender is not None:
                    break
            if sender is None:
                return None, None, "non_message_event"
        else:
            sender = str(
                json_payload.get("from")
                or json_payload.get("From")
                or json_payload.get("sender")
                or ""
            ).strip()
            body = str(
                json_payload.get("body")
                or json_payload.get("Body")
                or json_payload.get("text")
                or json_payload.get("message")
                or ""
            ).strip()
    else:
        return None, None, "empty_payload"

    if not phone_matches(sender, allowed_from):
        return sender, None, "unauthorized_sender"

    code = extract_totp_code(body)
    if not code:
        return sender, None, "no_totp_found"
    return sender, code, None


@dataclass
class TotpNotificationConfig:
    public_url: str = ""
    web_secret: str = ""
    # WhatsApp CallMeBot (outbound free WhatsApp notifications)
    whatsapp_callmebot_phone: str = ""
    whatsapp_callmebot_apikey: str = ""
    # WhatsApp Cloud API (Meta 2-way WhatsApp)
    whatsapp_cloud_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_to: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_allowed_from: str = ""
    # Twilio WhatsApp (2-way WhatsApp)
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_whatsapp_from: str = ""
    twilio_whatsapp_to: str = ""
    # Telegram Bot (2-way zero-tunnel mobile notifications + reply)
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    # ntfy.sh (zero-account mobile push notification)
    ntfy_topic: str = ""
    ntfy_server: str = "https://ntfy.sh"
    ntfy_token: str = ""
    # Generic outbound webhook (Pushover / Discord / Slack / IFTTT / Make)
    notify_webhook_url: str = ""
    # SMTP Email (triggers Gmail/phone push notification)
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    notify_email_to: str = ""
    # Sinch Conversation API (WhatsApp / SMS / RCS)
    sinch_project_id: str = ""
    sinch_key_id: str = ""
    sinch_key_secret: str = ""
    sinch_app_id: str = ""
    sinch_region: str = "us"
    sinch_to_phone: str = ""
    sinch_channels: str = "WHATSAPP,SMS"
    # Optional macOS Notification Center alert
    macos_notify: bool = False

    @classmethod
    def from_env(cls) -> "TotpNotificationConfig":
        return cls(
            public_url=os.getenv("TOTP_PUBLIC_URL", "").strip(),
            web_secret=(os.getenv("TOTP_WEB_SECRET") or os.getenv("WEBHOOK_SECRET") or "").strip(),
            whatsapp_callmebot_phone=os.getenv("WHATSAPP_CALLMEBOT_PHONE", "").strip(),
            whatsapp_callmebot_apikey=os.getenv("WHATSAPP_CALLMEBOT_APIKEY", "").strip(),
            whatsapp_cloud_token=os.getenv("WHATSAPP_CLOUD_TOKEN", "").strip(),
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            whatsapp_to=os.getenv("WHATSAPP_TO", "").strip(),
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip(),
            whatsapp_allowed_from=os.getenv("WHATSAPP_ALLOWED_FROM", "").strip(),
            twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            twilio_whatsapp_from=os.getenv("TWILIO_WHATSAPP_FROM", "").strip(),
            twilio_whatsapp_to=os.getenv("TWILIO_WHATSAPP_TO", "").strip(),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            ntfy_topic=os.getenv("NTFY_TOPIC", "").strip(),
            ntfy_server=(os.getenv("NTFY_SERVER", "https://ntfy.sh") or "https://ntfy.sh").strip(),
            ntfy_token=os.getenv("NTFY_TOKEN", "").strip(),
            notify_webhook_url=os.getenv("NOTIFY_WEBHOOK_URL", "").strip(),
            smtp_host=(os.getenv("SMTP_HOST", "smtp.gmail.com") or "smtp.gmail.com").strip(),
            smtp_port=int(os.getenv("SMTP_PORT", "587") or 587),
            smtp_user=os.getenv("SMTP_USER", "").strip(),
            smtp_pass=os.getenv("SMTP_PASS", "").strip(),
            notify_email_to=os.getenv("NOTIFY_EMAIL_TO", "").strip(),
            sinch_project_id=(os.getenv("SINCH_PROJECT_ID") or os.getenv("PROJECT_ID") or "").strip(),
            sinch_key_id=(os.getenv("SINCH_KEY_ID") or os.getenv("KEY_ID") or "").strip(),
            sinch_key_secret=(os.getenv("SINCH_KEY_SECRET") or os.getenv("KEY_SECRET") or "").strip(),
            sinch_app_id=(os.getenv("SINCH_CONVERSATION_APP_ID") or os.getenv("CONVERSATION_APP_ID") or "").strip(),
            sinch_region=(os.getenv("SINCH_CONVERSATION_REGION") or os.getenv("CONVERSATION_REGION") or "us").strip(),
            sinch_to_phone=(os.getenv("SINCH_TO_PHONE") or "").strip(),
            sinch_channels=(os.getenv("SINCH_CHANNELS") or "WHATSAPP,SMS").strip(),
            macos_notify=(os.getenv("TOTP_MACOS_NOTIFY") or os.getenv("MACOS_NOTIFY") or "").strip().lower()
            in {"1", "true", "yes", "on"},
        )

    def effective_whatsapp_allowed_from(self) -> str:
        """
        Returns explicit `WHATSAPP_ALLOWED_FROM`, or defaults to the user's configured
        WhatsApp number(s) so `/webhook/whatsapp` does not accept arbitrary senders.
        """
        if self.whatsapp_allowed_from:
            return self.whatsapp_allowed_from
        candidates = [
            self.whatsapp_to,
            self.twilio_whatsapp_to,
            self.whatsapp_callmebot_phone,
            self.sinch_to_phone,
        ]
        seen = []
        for c in candidates:
            v = (c or "").strip()
            if v and v not in seen:
                seen.append(v)
        return ",".join(seen)


class TotpNotifier:
    """
    Sends daily morning Angel One TOTP prompts and login confirmations to the
    user's phone via any configured channel:
    WhatsApp (CallMeBot / Cloud API / Twilio), Telegram, ntfy.sh, Email/Gmail,
    generic Webhook, or macOS Notification Center.
    """

    def __init__(
        self,
        config: Optional[TotpNotificationConfig] = None,
        http_client: Any = None,
        smtp_factory: Optional[Callable[..., Any]] = None,
        timeout: float = 10.0,
    ):
        self.config = config or TotpNotificationConfig.from_env()
        self.http = http_client or requests
        self.smtp_factory = smtp_factory or smtplib.SMTP
        self.timeout = timeout

    def configured_channels(self) -> List[str]:
        channels: List[str] = []
        c = self.config
        if c.whatsapp_callmebot_phone and c.whatsapp_callmebot_apikey:
            channels.append("whatsapp_callmebot")
        if c.whatsapp_cloud_token and c.whatsapp_phone_number_id and c.whatsapp_to:
            channels.append("whatsapp_cloud")
        if (
            c.twilio_account_sid
            and c.twilio_auth_token
            and c.twilio_whatsapp_from
            and c.twilio_whatsapp_to
        ):
            channels.append("twilio_whatsapp")
        if c.telegram_bot_token and c.telegram_chat_id:
            channels.append("telegram")
        if c.ntfy_topic:
            channels.append("ntfy")
        if c.notify_webhook_url:
            channels.append("webhook")
        if c.smtp_user and c.smtp_pass and (c.notify_email_to or c.smtp_user):
            channels.append("email")
        if (
            c.sinch_project_id
            and c.sinch_key_id
            and c.sinch_key_secret
            and c.sinch_app_id
            and (c.sinch_to_phone or c.whatsapp_callmebot_phone or c.whatsapp_to)
        ):
            channels.append("sinch")
        if c.macos_notify and platform.system() == "Darwin":
            channels.append("macos")
        return channels

    def build_totp_url(self) -> str:
        base = self.config.public_url.rstrip("/")
        if not base:
            return ""
        if base.endswith("/totp"):
            return base
        return f"{base}/totp"

    def build_prompt_message(self, client_code: str = "", extra_text: str = "") -> str:
        date_str = datetime.now().strftime("%Y-%m-%d")
        who = f" ({client_code})" if client_code else ""
        lines = [
            f"NIFTY F&O Engine ({date_str}): Please send today's 6-digit Angel One TOTP{who}."
        ]
        two_way = []
        if "telegram" in self.configured_channels():
            two_way.append("reply here on Telegram with the 6-digit code")
        if any(ch in self.configured_channels() for ch in ("whatsapp_cloud", "twilio_whatsapp", "sinch")):
            two_way.append("reply here on WhatsApp with the 6-digit code")
        totp_url = self.build_totp_url()
        if totp_url:
            two_way.append(f"submit on your phone at {totp_url}")
        if two_way:
            lines.append("You can " + " OR ".join(two_way) + ".")
        if extra_text:
            lines.append(extra_text)
        return "\n".join(lines)

    def send_morning_prompt(self, client_code: str = "", extra_text: str = "") -> Dict[str, dict]:
        msg = self.build_prompt_message(client_code=client_code, extra_text=extra_text)
        return self._dispatch_all(
            title="Angel One TOTP Needed",
            message=msg,
            click_url=self.build_totp_url(),
        )

    def send_confirmation(self, message: str) -> Dict[str, dict]:
        return self._dispatch_all(
            title="NIFTY F&O Engine Authenticated",
            message=message,
            click_url="",
        )

    def send_alert(self, title: str, message: str, click_url: str = "") -> Dict[str, dict]:
        """Send an operational alert (battery low, feed stall, etc.) to all channels."""
        return self._dispatch_all(
            title=title,
            message=message,
            click_url=click_url,
        )

    def _dispatch_all(self, title: str, message: str, click_url: str = "") -> Dict[str, dict]:
        results: Dict[str, dict] = {}
        for ch in self.configured_channels():
            try:
                if ch == "whatsapp_callmebot":
                    results[ch] = self._send_whatsapp_callmebot(message)
                elif ch == "whatsapp_cloud":
                    results[ch] = self._send_whatsapp_cloud(message)
                elif ch == "twilio_whatsapp":
                    results[ch] = self._send_twilio_whatsapp(message)
                elif ch == "telegram":
                    results[ch] = self._send_telegram(message)
                elif ch == "ntfy":
                    results[ch] = self._send_ntfy(message, title=title, click_url=click_url)
                elif ch == "webhook":
                    results[ch] = self._send_webhook(title=title, message=message, click_url=click_url)
                elif ch == "email":
                    results[ch] = self._send_email(subject=title, message=message)
                elif ch == "sinch":
                    results[ch] = self._send_sinch(message)
                elif ch == "macos":
                    results[ch] = self._send_macos_notification(title=title, message=message)
            except Exception as exc:
                results[ch] = {"ok": False, "error": str(exc)}
        return results

    @staticmethod
    def _http_result(resp: Any) -> dict:
        code = getattr(resp, "status_code", None)
        ok = isinstance(code, int) and 200 <= code < 300
        res: Dict[str, Any] = {"ok": ok, "status_code": code}
        if not ok:
            txt = getattr(resp, "text", "")
            if isinstance(txt, str) and txt.strip():
                res["error"] = txt.strip()[:200]
        return res

    def _send_whatsapp_callmebot(self, message: str) -> dict:
        phone = quote_plus(self.config.whatsapp_callmebot_phone)
        apikey = quote_plus(self.config.whatsapp_callmebot_apikey)
        text = quote_plus(message)
        url = f"https://api.callmebot.com/whatsapp.php?phone={phone}&text={text}&apikey={apikey}"
        resp = self.http.get(url, timeout=self.timeout)
        res = self._http_result(resp)
        body = getattr(resp, "text", "")
        if res["ok"] and isinstance(body, str) and body.strip().upper().startswith("ERROR"):
            res["ok"] = False
            res["error"] = body.strip()[:200]
        return res

    def _send_whatsapp_cloud(self, message: str) -> dict:
        url = f"https://graph.facebook.com/v19.0/{self.config.whatsapp_phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.config.whatsapp_cloud_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": normalize_phone(self.config.whatsapp_to),
            "type": "text",
            "text": {"body": message},
        }
        resp = self.http.post(url, json=payload, headers=headers, timeout=self.timeout)
        return self._http_result(resp)

    def _send_twilio_whatsapp(self, message: str) -> dict:
        url = (
            f"https://api.twilio.com/2010-04-01/Accounts/"
            f"{self.config.twilio_account_sid}/Messages.json"
        )
        from_num = self.config.twilio_whatsapp_from
        to_num = self.config.twilio_whatsapp_to
        if not from_num.startswith("whatsapp:"):
            from_num = f"whatsapp:{from_num}"
        if not to_num.startswith("whatsapp:"):
            to_num = f"whatsapp:{to_num}"
        resp = self.http.post(
            url,
            data={"From": from_num, "To": to_num, "Body": message},
            auth=(self.config.twilio_account_sid, self.config.twilio_auth_token),
            timeout=self.timeout,
        )
        return self._http_result(resp)

    def _send_telegram(self, message: str) -> dict:
        chat_id = self.config.telegram_chat_id.split(",")[0].strip()
        url = f"https://api.telegram.org/bot{self.config.telegram_bot_token}/sendMessage"
        resp = self.http.post(
            url,
            json={"chat_id": chat_id, "text": message},
            timeout=self.timeout,
        )
        return self._http_result(resp)

    def _send_ntfy(self, message: str, title: str, click_url: str = "") -> dict:
        server = self.config.ntfy_server.rstrip("/")
        topic = self.config.ntfy_topic.lstrip("/")
        url = f"{server}/{topic}"
        headers = {
            "Title": title,
            "Priority": "high",
            "Tags": "key,chart_with_upwards_trend",
        }
        if click_url:
            headers["Click"] = click_url
            headers["Actions"] = f"view, Enter TOTP, {click_url}"
        if self.config.ntfy_token:
            headers["Authorization"] = f"Bearer {self.config.ntfy_token}"
        resp = self.http.post(
            url,
            data=message.encode("utf-8"),
            headers=headers,
            timeout=self.timeout,
        )
        return self._http_result(resp)

    def _send_webhook(self, title: str, message: str, click_url: str = "") -> dict:
        payload = {
            "title": title,
            "message": message,
            "text": message,
            "content": message,
            "totp_url": click_url,
            "timestamp": datetime.now().isoformat(),
        }
        resp = self.http.post(self.config.notify_webhook_url, json=payload, timeout=self.timeout)
        return self._http_result(resp)

    def _send_email(self, subject: str, message: str) -> dict:
        to_addr = self.config.notify_email_to or self.config.smtp_user
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.config.smtp_user
        msg["To"] = to_addr
        msg.set_content(message)

        with self.smtp_factory(self.config.smtp_host, self.config.smtp_port, timeout=self.timeout) as server:
            server.starttls()
            server.login(self.config.smtp_user, self.config.smtp_pass)
            server.send_message(msg)
        return {"ok": True, "to": to_addr}

    def _send_sinch(self, message: str) -> dict:
        c = self.config
        token_resp = self.http.post(
            "https://auth.sinch.com/oauth2/token",
            data={"grant_type": "client_credentials"},
            auth=(c.sinch_key_id, c.sinch_key_secret),
            timeout=self.timeout,
        )
        tok_res = self._http_result(token_resp)
        if not tok_res["ok"]:
            return tok_res
        access_token = (token_resp.json() if hasattr(token_resp, "json") else {}).get("access_token")
        if not access_token:
            return {"ok": False, "error": "Sinch OAuth2 response missing access_token"}

        raw_to = c.sinch_to_phone or c.whatsapp_callmebot_phone or c.whatsapp_to
        digits = normalize_phone(raw_to)
        e164 = f"+{digits}" if not raw_to.strip().startswith("+") else raw_to.strip()
        if len(digits) == 10:
            e164 = f"+91{digits}"

        ch_list = [ch.strip().upper() for ch in c.sinch_channels.split(",") if ch.strip()] or ["WHATSAPP", "SMS"]
        identities = [
            {
                "channel": ch,
                "identity": digits if ch == "WHATSAPP" else e164,
            }
            for ch in ch_list
        ]
        url = (
            f"https://{c.sinch_region}.conversation.api.sinch.com/v1/projects/"
            f"{c.sinch_project_id}/messages:send"
        )
        payload = {
            "app_id": c.sinch_app_id,
            "recipient": {"identified_by": {"channel_identities": identities}},
            "message": {"text_message": {"text": message}},
        }
        resp = self.http.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
        )
        return self._http_result(resp)

    def _send_macos_notification(self, title: str, message: str) -> dict:
        safe_title = title.replace('"', '\\"')
        safe_msg = message.replace("\n", " ").replace('"', '\\"')
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
            check=False,
            capture_output=True,
            timeout=5,
        )
        return {"ok": True}


class TelegramTotpPoller:
    """
    Long-polls Telegram `getUpdates` so the user can reply with their 6-digit TOTP
    from the Telegram mobile app without needing any port forwarding or tunnel.
    """

    def __init__(
        self,
        bot_token: str,
        allowed_chat_id: str,
        on_totp: Callable[[str, str], Tuple[bool, str]],
        http_client: Any = None,
        poll_timeout: int = 15,
        stop_on_success: bool = True,
        ignore_older_than_epoch: Optional[float] = None,
    ):
        self.bot_token = bot_token.strip()
        self.allowed_chat_ids = {
            cid.strip() for cid in str(allowed_chat_id).split(",") if cid.strip()
        }
        self.on_totp = on_totp
        self.http = http_client or requests
        self.poll_timeout = poll_timeout
        self.stop_on_success = stop_on_success
        self.min_msg_epoch = (
            ignore_older_than_epoch
            if ignore_older_than_epoch is not None
            else (time.time() - 30.0)
        )
        self._offset: Optional[int] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _reply(self, chat_id: str, text: str) -> None:
        try:
            self.http.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                timeout=10,
            )
        except Exception:
            pass

    def poll_once(self) -> bool:
        """
        Executes a single `getUpdates` poll cycle. Returns True if a TOTP succeeded.
        """
        if self._stop_event.is_set() or not self.allowed_chat_ids:
            return False

        params: Dict[str, Any] = {"timeout": self.poll_timeout}
        if self._offset is not None:
            params["offset"] = self._offset

        resp = self.http.get(
            f"https://api.telegram.org/bot{self.bot_token}/getUpdates",
            params=params,
            timeout=self.poll_timeout + 10,
        )
        if self._stop_event.is_set():
            return False

        data = resp.json() if hasattr(resp, "json") else {}
        if not data.get("ok"):
            return False

        for update in data.get("result") or []:
            if self._stop_event.is_set():
                return False
            upd_id = update.get("update_id")
            if upd_id is not None:
                self._offset = int(upd_id) + 1
            msg = update.get("message") or update.get("edited_message") or {}
            if not msg:
                continue
            chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
            if chat_id not in self.allowed_chat_ids:
                continue
            msg_date = float(msg.get("date") or 0)
            if msg_date and msg_date < self.min_msg_epoch:
                continue
            text = (msg.get("text") or "").strip()
            code = extract_totp_code(text)
            if not code:
                if text:
                    self._reply(
                        chat_id,
                        "Please reply with your 6-digit Angel One TOTP (e.g. 123456) to authenticate today's session.",
                    )
                continue

            ok, detail = self.on_totp(code, "telegram")
            if ok:
                self._reply(chat_id, f"Angel One TOTP verified. {detail}")
                if self.stop_on_success:
                    self._stop_event.set()
                return True
            self._reply(chat_id, f"TOTP failed ({detail}). Please send a fresh 6-digit TOTP.")
        return False

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception:
                self._stop_event.wait(2.0)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def wait_for_remote_totp(
    angel_client: Any,
    notifier: Optional[TotpNotifier] = None,
    totp_event: Optional[threading.Event] = None,
    timeout_seconds: float = 3600.0,
    poll_interval: float = 2.0,
    notify: bool = True,
    enable_telegram_poller: bool = True,
    ignore_cached_tokens: bool = False,
) -> bool:
    """
    Waits until Angel One SmartAPI is authenticated for today via:
    - existing valid `tokens.json` (unless `ignore_cached_tokens=True`)
    - HTTP `/auth/totp` or `/webhook/whatsapp` (signaling `totp_event`)
    - Telegram 2-way bot reply (`TelegramTotpPoller`)
    Returns True if authenticated before timeout, False otherwise.
    """
    if not ignore_cached_tokens and angel_client.load_tokens():
        return True

    wait_started_at = datetime.now()
    event = totp_event or threading.Event()
    notif = notifier or TotpNotifier()

    if notify and notif.configured_channels():
        notif.send_morning_prompt(client_code=getattr(angel_client, "client_code", ""))

    poller: Optional[TelegramTotpPoller] = None
    if (
        enable_telegram_poller
        and notif.config.telegram_bot_token
        and notif.config.telegram_chat_id
    ):
        def _handle_tg_totp(code: str, source: str) -> Tuple[bool, str]:
            try:
                angel_client.login_with_totp(totp_code=code, use_cached_tokens=False)
                event.set()
                return True, f"Session cached for {datetime.now().strftime('%Y-%m-%d')}."
            except Exception as exc:
                return False, str(exc)

        poller = TelegramTotpPoller(
            bot_token=notif.config.telegram_bot_token,
            allowed_chat_id=notif.config.telegram_chat_id,
            on_totp=_handle_tg_totp,
            stop_on_success=True,
        )
        poller.start()

    def _is_authenticated_now() -> bool:
        if not ignore_cached_tokens:
            if getattr(angel_client, "auth_token", None):
                return True
            return bool(angel_client.load_tokens())
        if event.is_set() and (getattr(angel_client, "auth_token", None) or angel_client.load_tokens()):
            return True
        session_saved = (getattr(angel_client, "session_data", None) or {}).get("savedAt")
        if getattr(angel_client, "auth_token", None) and session_saved:
            try:
                if datetime.fromisoformat(str(session_saved)) >= wait_started_at:
                    return True
            except ValueError:
                pass
        tpath = getattr(angel_client, "tokens_path", None)
        if tpath:
            from .angel_client import AngelFNOClient

            valid, data = AngelFNOClient.inspect_tokens(tpath)
            if valid and data.get("savedAt"):
                try:
                    if datetime.fromisoformat(str(data["savedAt"])) >= wait_started_at:
                        return bool(angel_client.load_tokens())
                except ValueError:
                    pass
        return False

    deadline = time.time() + float(timeout_seconds)
    try:
        while time.time() < deadline:
            if _is_authenticated_now():
                return True
            if event.wait(timeout=poll_interval):
                if _is_authenticated_now():
                    return True
        return _is_authenticated_now()
    finally:
        if poller:
            poller.stop()
