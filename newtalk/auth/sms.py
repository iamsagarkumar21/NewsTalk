from __future__ import annotations

import logging
from typing import Protocol

import httpx

from newtalk.auth.phone import mask_phone
from newtalk.config import settings

logger = logging.getLogger(__name__)

# httpx logs every request URL at INFO, and the MSG91 URL carries the phone and OTP
# as query params. Pin these loggers to WARNING so they never reach the server log,
# regardless of any later logging.basicConfig(level=INFO).
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class SmsError(Exception):
    pass


class SmsProvider(Protocol):
    def send_otp(self, phone_e164: str, code: str) -> None: ...

    def send_notice(self, phone_e164: str, key: str, variables: dict) -> None: ...


class ConsoleSmsProvider:
    """Development only: prints the OTP to the server log instead of sending an SMS."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.notices: list[tuple[str, str, dict]] = []

    def send_otp(self, phone_e164: str, code: str) -> None:
        self.sent.append((phone_e164, code))
        logger.warning("DEV OTP for %s: %s", mask_phone(phone_e164), code)

    def send_notice(self, phone_e164: str, key: str, variables: dict) -> None:
        self.notices.append((phone_e164, key, variables))
        logger.warning("DEV SMS notice %s for %s", key, mask_phone(phone_e164))


class Msg91Provider:
    URL = "https://control.msg91.com/api/v5/otp"

    FLOW_URL = "https://control.msg91.com/api/v5/flow"

    def __init__(
        self,
        authkey: str,
        template_id: str,
        client: httpx.Client | None = None,
        notice_templates: dict[str, str | None] | None = None,
    ):
        self._authkey = authkey
        self._template_id = template_id
        self._notice_templates = notice_templates or {}
        self._client = client or httpx.Client(timeout=10)

    def send_otp(self, phone_e164: str, code: str) -> None:
        params = {
            "template_id": self._template_id,
            "mobile": phone_e164.lstrip("+"),
            "otp": code,
            "otp_expiry": 5,
        }
        # authkey goes in a header so it never appears in URLs/logs.
        headers = {"authkey": self._authkey, "Accept": "application/json"}
        try:
            response = self._client.post(self.URL, params=params, headers=headers, json={})
        except httpx.HTTPError as exc:
            raise SmsError(f"sms provider unreachable: {type(exc).__name__}") from None
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = None
        # MSG91 can report failures with HTTP 200 ("type": "error" or code 201).
        if (
            response.status_code != 200
            or not isinstance(body, dict)
            or body.get("type") == "error"
            or str(body.get("code")) == "201"
        ):
            raise SmsError(f"sms provider rejected the request (HTTP {response.status_code})")

    def send_notice(self, phone_e164: str, key: str, variables: dict) -> None:
        template = self._notice_templates.get(key)
        if not template:
            raise SmsError(f"no MSG91 template configured for notice '{key}'")
        payload = {
            "template_id": template,
            "recipients": [{"mobiles": phone_e164.lstrip("+"), **variables}],
        }
        headers = {"authkey": self._authkey, "Accept": "application/json"}
        try:
            response = self._client.post(self.FLOW_URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise SmsError(f"sms provider unreachable: {type(exc).__name__}") from None
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = None
        if response.status_code != 200 or not isinstance(body, dict) or body.get("type") == "error":
            raise SmsError(f"sms provider rejected the notice (HTTP {response.status_code})")


def get_sms_provider() -> SmsProvider:
    if settings.SMS_PROVIDER == "msg91":
        if not (settings.MSG91_AUTHKEY and settings.MSG91_OTP_TEMPLATE_ID):
            raise RuntimeError("MSG91_AUTHKEY and MSG91_OTP_TEMPLATE_ID must be set for SMS_PROVIDER=msg91")
        return Msg91Provider(
            settings.MSG91_AUTHKEY,
            settings.MSG91_OTP_TEMPLATE_ID,
            notice_templates={
                "missed_call": settings.MSG91_TEMPLATE_MISSED,
                "trial_ended": settings.MSG91_TEMPLATE_TRIAL_ENDED,
            },
        )
    if settings.APP_ENV == "production":
        raise RuntimeError("SMS_PROVIDER=console is not allowed when APP_ENV=production")
    return ConsoleSmsProvider()
