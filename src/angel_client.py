import json
import os
import threading
import time
import webbrowser
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pyotp
from SmartApi import SmartConnect
from SmartApi.smartWebSocketV2 import SmartWebSocketV2

from .nifty_universe import NIFTY_SPOT_TOKEN, is_valid_nifty_fno_symbol, is_valid_nifty_spot


class AngelFNOClient:
    """
    Angel SmartAPI client tailored strictly for NIFTY Spot & NIFTY F&O.
    Supports TOTP authentication (user-supplied 6-digit TOTP or TOTP_SECRET via pyotp)
    and token caching.
    """

    def __init__(
        self,
        api_key: str,
        client_code: str,
        password: str = "",
        totp_secret: str = "",
        tokens_path: str = "tokens.json",
        smart_api_factory: Optional[Callable[[str], SmartConnect]] = None,
    ):
        self.api_key = api_key
        self.client_code = client_code
        self.password = password
        self.totp_secret = totp_secret
        self.tokens_path = tokens_path
        self.smart_api = (
            smart_api_factory(api_key) if smart_api_factory else SmartConnect(api_key=api_key)
        )
        self.session_data: Optional[dict] = None
        self.auth_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.feed_token: Optional[str] = None
        self._login_lock = threading.RLock()

    @staticmethod
    def _normalize_jwt(token: Optional[str]) -> Optional[str]:
        if not token:
            return token
        s = str(token).strip()
        if s.lower().startswith("bearer "):
            s = s[7:].strip()
        return s

    def resolve_totp(
        self,
        totp_code: Optional[str] = None,
        prompt_fn: Optional[Callable[[str], str]] = None,
        force_prompt: bool = False,
    ) -> str:
        """
        Resolves a 6-digit TOTP code in priority order:
        1. Explicitly passed `totp_code` (e.g. CLI --totp or caller input)
        2. `self.totp_secret` via pyotp (unless `force_prompt=True`)
        3. Interactive prompt_fn (defaults to `input`)
        """
        if totp_code and str(totp_code).strip():
            code = str(totp_code).strip()
            if not (code.isdigit() and len(code) == 6):
                raise ValueError(f"Invalid TOTP format: expected 6 digits, got {code!r}")
            return code

        if not force_prompt and self.totp_secret and str(self.totp_secret).strip():
            return pyotp.TOTP(self.totp_secret.strip()).now()

        prompter = prompt_fn or input
        entered = str(prompter("Enter 6-digit Angel One TOTP: ")).strip()
        if not (entered.isdigit() and len(entered) == 6):
            raise ValueError(f"Invalid TOTP format: expected 6 digits, got {entered!r}")
        return entered

    def login_with_totp(
        self,
        totp_code: Optional[str] = None,
        use_cached_tokens: bool = True,
        prompt_fn: Optional[Callable[[str], str]] = None,
        force_prompt: bool = False,
    ) -> bool:
        """
        Authenticates with Angel SmartAPI using Client Code, Password/MPIN, and TOTP.
        """
        with self._login_lock:
            explicit_totp = totp_code is not None and str(totp_code).strip() != ""
            if use_cached_tokens and not explicit_totp and not force_prompt and self.load_tokens():
                return True

            if not all([self.api_key, self.client_code, self.password]):
                raise ValueError(
                    "Missing Angel credentials (api_key, client_code, or password/mpin)."
                )

            totp = self.resolve_totp(
                totp_code=totp_code, prompt_fn=prompt_fn, force_prompt=force_prompt
            )
            response = self.smart_api.generateSession(self.client_code, self.password, totp)

            if not response or not response.get("status"):
                msg = response.get("message") if isinstance(response, dict) else str(response)
                raise RuntimeError(f"Angel TOTP login failed: {msg}")

            data = response.get("data", {})
            self.auth_token = self._normalize_jwt(data.get("jwtToken"))
            self.refresh_token = data.get("refreshToken")
            self.feed_token = data.get("feedToken") or self.smart_api.getfeedToken()
            self.session_data = {
                "jwtToken": self.auth_token,
                "refreshToken": self.refresh_token,
                "feedToken": self.feed_token,
                "clientCode": self.client_code,
                "savedAt": datetime.now().isoformat(),
            }

            if self.auth_token:
                self.smart_api.setAccessToken(self.auth_token)
            if self.refresh_token:
                self.smart_api.setRefreshToken(self.refresh_token)
            if self.feed_token:
                self.smart_api.setFeedToken(self.feed_token)
            self.smart_api.setUserId(self.client_code)

            self.save_tokens()
            return True

    def login_via_browser(
        self,
        use_cached_tokens: bool = True,
        url_input_fn: Optional[Callable[[str], str]] = None,
        open_browser: bool = True,
    ) -> bool:
        """
        Publisher-login browser flow matching the equity trading repo:
        checks cached `tokens.json` first, then opens Angel Publisher Login and
        extracts `auth_token`, `feed_token`, `refresh_token` from the redirected URL.
        """
        with self._login_lock:
            if use_cached_tokens and self.load_tokens():
                return True
            if not self.api_key:
                raise ValueError("Missing Angel API key for browser login.")

            login_url = f"https://smartapi.angelone.in/publisher-login?api_key={self.api_key}"
            print("\n--- ANGEL ONE PUBLISHER LOGIN ---")
            print(f"1. Log in via browser at:\n   {login_url}")
            print("2. Copy the ENTIRE redirected URL from the address bar and paste it below.")
            if open_browser and url_input_fn is None:
                try:
                    webbrowser.open(login_url)
                except Exception:
                    pass

            prompter = url_input_fn or input
            redirected_url = str(prompter("Paste the Resulting URL here: ")).strip()
            parsed = urlparse(redirected_url)
            params = parse_qs(parsed.query) or parse_qs(parsed.fragment)

            auth_token = params.get("auth_token", [None])[0]
            feed_token = params.get("feed_token", [None])[0]
            refresh_token = params.get("refresh_token", [None])[0]
            if not auth_token:
                raise RuntimeError("Failed to extract auth_token from redirected URL.")

            self.auth_token = self._normalize_jwt(auth_token)
            self.feed_token = feed_token
            self.refresh_token = refresh_token
            self.session_data = {
                "jwtToken": self.auth_token,
                "refreshToken": self.refresh_token,
                "feedToken": self.feed_token,
                "clientCode": self.client_code,
                "savedAt": datetime.now().isoformat(),
            }

            self.smart_api.setAccessToken(self.auth_token)
            if self.feed_token:
                self.smart_api.setFeedToken(self.feed_token)
            if self.refresh_token:
                self.smart_api.setRefreshToken(self.refresh_token)
            if self.client_code:
                self.smart_api.setUserId(self.client_code)

            self.save_tokens()
            return True

    def login(
        self,
        method: str = "totp",
        totp_code: Optional[str] = None,
        use_cached_tokens: bool = True,
        force_totp_prompt: bool = False,
        prompt_fn: Optional[Callable[[str], str]] = None,
    ) -> bool:
        m = (method or "totp").strip().lower()
        if m == "browser":
            return self.login_via_browser(
                use_cached_tokens=use_cached_tokens,
                url_input_fn=prompt_fn,
            )
        if m == "totp":
            return self.login_with_totp(
                totp_code=totp_code,
                use_cached_tokens=use_cached_tokens,
                prompt_fn=prompt_fn,
                force_prompt=force_totp_prompt,
            )
        raise ValueError(f"Unsupported login method: {method!r}. Expected 'totp' or 'browser'.")

    @staticmethod
    def inspect_tokens(tokens_path: str = "tokens.json") -> Tuple[bool, dict]:
        if not os.path.exists(tokens_path):
            return False, {}
        try:
            with open(tokens_path, "r") as f:
                data = json.load(f)
            jwt = data.get("jwtToken")
            if not jwt:
                return False, {}
            saved_at = data.get("savedAt")
            if saved_at:
                try:
                    if datetime.fromisoformat(str(saved_at)).date() != datetime.now().date():
                        return False, data
                except ValueError:
                    pass
            return True, data
        except Exception:
            return False, {}

    def save_tokens(self) -> None:
        with self._login_lock:
            if not self.session_data:
                return
            parent = os.path.dirname(self.tokens_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.tokens_path}.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp_path, "w") as f:
                json.dump(self.session_data, f, indent=2)
            os.replace(tmp_path, self.tokens_path)

    def load_tokens(self) -> bool:
        with self._login_lock:
            valid, data = self.inspect_tokens(self.tokens_path)
            if not valid:
                return False
            self.session_data = data
            self.auth_token = self._normalize_jwt(data.get("jwtToken"))
            self.refresh_token = data.get("refreshToken")
            self.feed_token = data.get("feedToken")

            self.smart_api.setAccessToken(self.auth_token)
            if self.feed_token:
                self.smart_api.setFeedToken(self.feed_token)
            if self.refresh_token:
                self.smart_api.setRefreshToken(self.refresh_token)
            self.smart_api.setUserId(self.client_code)
            return True

    def get_ltp(self, exchange: str, tradingsymbol: str, symboltoken: str) -> Optional[float]:
        if exchange == "NSE" and not is_valid_nifty_spot(symbol=tradingsymbol, token=symboltoken):
            raise ValueError(f"Only NIFTY spot allowed on NSE, got {tradingsymbol}/{symboltoken}")
        if exchange == "NFO" and not is_valid_nifty_fno_symbol(tradingsymbol, exchange="NFO"):
            raise ValueError(f"Only NIFTY F&O allowed on NFO, got {tradingsymbol}")
        if exchange not in {"NSE", "NFO"}:
            raise ValueError(f"Unsupported exchange for NIFTY F&O engine: {exchange}")

        resp = self.smart_api.ltpData(exchange, tradingsymbol, str(symboltoken))
        if resp and resp.get("status") and resp.get("data"):
            return float(resp["data"]["ltp"])
        return None

    def get_basket_margin(self, positions: List[dict]) -> Optional[float]:
        """
        Calls Angel SmartAPI Margin Calculator API (`getMarginApi`) for multi-leg basket
        (e.g. BUY hedge leg + SELL short leg) to fetch exact broker SPAN + Exposure margin.
        """
        try:
            resp = self.smart_api.getMarginApi({"positions": positions})
            if resp and resp.get("status") and resp.get("data"):
                total = resp["data"].get("totalMarginRequired")
                if total is not None:
                    return float(total)
        except Exception:
            return None
        return None

    def fetch_historical_data(
        self,
        token: str,
        interval: str,
        from_date: str,
        to_date: str,
        exchange: str = "NSE",
        tradingsymbol: Optional[str] = None,
        cache_dir: str = "data/historical",
        use_cache: bool = True,
    ) -> pd.DataFrame:
        if exchange == "NSE" and str(token) != NIFTY_SPOT_TOKEN:
            raise ValueError(f"Only NIFTY Spot token {NIFTY_SPOT_TOKEN} is allowed on NSE.")
        if exchange == "NFO" and tradingsymbol and not is_valid_nifty_fno_symbol(tradingsymbol, exchange="NFO"):
            raise ValueError(f"Only NIFTY F&O contracts allowed, got {tradingsymbol}")

        os.makedirs(cache_dir, exist_ok=True)
        f_clean = from_date.replace(" ", "_").replace(":", "")
        t_clean = to_date.replace(" ", "_").replace(":", "")
        cache_file = os.path.join(cache_dir, f"{exchange}_{token}_{interval}_{f_clean}_{t_clean}.csv")

        if use_cache and os.path.exists(cache_file):
            df = pd.read_csv(cache_file)
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            return df

        start_dt = datetime.strptime(from_date, "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(to_date, "%Y-%m-%d %H:%M")
        max_days = 20 if "MINUTE" in interval else 90

        minute_map = {
            "ONE_MINUTE": 1,
            "THREE_MINUTE": 3,
            "FIVE_MINUTE": 5,
            "FIFTEEN_MINUTE": 15,
            "THIRTY_MINUTE": 30,
            "ONE_HOUR": 60,
            "ONE_DAY": 1440,
        }
        delta_mins = minute_map.get(interval, 1440)

        all_dfs = []
        current_start = start_dt
        while current_start < end_dt:
            current_end = min(end_dt, current_start + pd.Timedelta(days=max_days))
            params = {
                "exchange": exchange,
                "symboltoken": str(token),
                "interval": interval,
                "fromdate": current_start.strftime("%Y-%m-%d %H:%M"),
                "todate": current_end.strftime("%Y-%m-%d %H:%M"),
            }
            data = None
            for attempt in range(4):
                try:
                    data = self.smart_api.getCandleData(params)
                    break
                except Exception as exc:
                    msg = str(exc).lower()
                    if attempt < 3 and ("access" in msg or "rate" in msg or "exceed" in msg):
                        time.sleep(1.5 * (2 ** attempt))
                        continue
                    raise
            if data and data.get("status") and data.get("data"):
                cols = ["timestamp", "open", "high", "low", "close", "volume"]
                chunk = pd.DataFrame(data["data"], columns=cols)
                chunk["timestamp"] = pd.to_datetime(chunk["timestamp"])
                for col in ["open", "high", "low", "close", "volume"]:
                    chunk[col] = pd.to_numeric(chunk[col])
                all_dfs.append(chunk)
            current_start = current_end + pd.Timedelta(minutes=delta_mins)
            time.sleep(0.35)

        if not all_dfs:
            return pd.DataFrame()

        final_df = (
            pd.concat(all_dfs)
            .drop_duplicates(subset=["timestamp"])
            .sort_values("timestamp")
            .reset_index(drop=True)
        )
        if use_cache:
            final_df.to_csv(cache_file, index=False)
        return final_df

    def create_websocket(self) -> Optional[SmartWebSocketV2]:
        if not self.auth_token or not self.feed_token:
            if not self.load_tokens():
                return None
        return SmartWebSocketV2(
            auth_token=self.auth_token,
            api_key=self.api_key,
            client_code=self.client_code,
            feed_token=self.feed_token,
        )
