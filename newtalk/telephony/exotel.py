from __future__ import annotations

import logging
from urllib.parse import urlparse

import httpx

from newtalk.config import settings
from newtalk.config.product import CALL_MAX_SECONDS, PHONE_SAMPLE_RATE
from newtalk.telephony.provider import TelephonyError, TelephonyProvider

logger = logging.getLogger(__name__)


class ExotelProvider:
    def __init__(
        self,
        sid,
        api_key,
        api_token,
        caller_id,
        public_base_url,
        status_secret,
        base_url: str = "https://api.in.exotel.com",
        client: httpx.Client | None = None,
    ):
        self._sid, self._key, self._token = sid, api_key, api_token
        self._caller_id = caller_id
        self._public = public_base_url.rstrip("/")
        self._secret = status_secret
        self._base = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=15)

    def stream_url(self, token: str, sample_rate: int = PHONE_SAMPLE_RATE) -> str:
        host = urlparse(self._public).netloc
        return f"wss://{host}/ws/exotel/{token}?sample-rate={sample_rate}"

    def place_call(self, *, to_e164: str, token: str, attempt_id: int) -> str:
        data = {
            "From": to_e164,
            "CallerId": self._caller_id,
            "StreamUrl": self.stream_url(token),
            "StreamType": "bidirectional",
            "StatusCallback": f"{self._public}/telephony/exotel/status?k={self._secret}",
            "StatusCallbackEvents[]": "terminal",
            "StatusCallbackContentType": "application/json",
            "TimeLimit": str(CALL_MAX_SECONDS + 30),
            "CustomField": f"a={attempt_id}",
        }
        url = f"{self._base}/v1/Accounts/{self._sid}/Calls/connect"
        try:
            response = self._client.post(url, data=data, auth=(self._key, self._token))
        except httpx.HTTPError as exc:
            raise TelephonyError(
                f"exotel unreachable: {type(exc).__name__}", retryable=True
            ) from None
        if response.status_code == 429 or response.status_code >= 500:
            raise TelephonyError(
                f"exotel error HTTP {response.status_code}", retryable=True
            )
        if response.status_code >= 400:
            raise TelephonyError(
                f"exotel rejected the call (HTTP {response.status_code})",
                retryable=False,
            )
        try:
            return response.json()["Call"]["Sid"]
        except (ValueError, KeyError, TypeError):
            raise TelephonyError(
                "exotel response had no call id", retryable=True
            ) from None


def get_telephony() -> TelephonyProvider | None:
    if settings.TELEPHONY_PROVIDER != "exotel":
        return None
    needed = (
        "EXOTEL_SID",
        "EXOTEL_API_KEY",
        "EXOTEL_API_TOKEN",
        "EXOTEL_CALLER_ID",
        "EXOTEL_STATUS_SECRET",
    )
    missing = [name for name in needed if not getattr(settings, name)]
    if missing:
        raise RuntimeError("missing Exotel settings: " + ", ".join(missing))
    if not (settings.PUBLIC_BASE_URL or "").startswith("https://"):
        raise RuntimeError("PUBLIC_BASE_URL must be an https:// URL for Exotel")
    return ExotelProvider(
        settings.EXOTEL_SID,
        settings.EXOTEL_API_KEY,
        settings.EXOTEL_API_TOKEN,
        settings.EXOTEL_CALLER_ID,
        settings.PUBLIC_BASE_URL,
        settings.EXOTEL_STATUS_SECRET,
    )
