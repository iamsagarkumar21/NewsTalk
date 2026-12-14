from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets
import threading

from newtalk.auth.sms import SmsError, SmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

OTP_TTL = datetime.timedelta(minutes=5)
RESEND_COOLDOWN = datetime.timedelta(seconds=30)
MAX_ATTEMPTS = 5
MAX_SENDS_PER_PHONE_HOUR = 3
MAX_SENDS_PER_IP_HOUR = 10
_HOUR = datetime.timedelta(hours=1)
# Single-process deployment: serialises check+create so parallel requests can't beat the caps.
_request_lock = threading.Lock()


class OtpError(Exception):
    def __init__(self, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


def _utcnow() -> datetime.datetime:
    return datetime.datetime.utcnow()


def _code_hash(phone: str, code: str) -> str:
    secret = settings.PHONE_HASH_PEPPER or settings.SESSION_SECRET
    if not secret:
        raise RuntimeError("PHONE_HASH_PEPPER or SESSION_SECRET must be configured")
    return hmac.new(secret.encode(), f"otp:{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def request_otp(
    repo: NewTalkRepository,
    sms: SmsProvider,
    phone_e164: str,
    ip: str | None,
    now: datetime.datetime | None = None,
) -> None:
    now = now or _utcnow()
    code = f"{secrets.randbelow(10**6):06d}"
    with _request_lock:
        last = repo.latest_otp(phone_e164)
        if last is not None and now - last.created_at < RESEND_COOLDOWN:
            wait = int((RESEND_COOLDOWN - (now - last.created_at)).total_seconds()) + 1
            raise OtpError("cooldown", f"Please wait {wait}s before asking for another code.", wait)
        since = now - _HOUR
        if repo.count_otp_sends(phone=phone_e164, since=since) >= MAX_SENDS_PER_PHONE_HOUR or (
            ip and repo.count_otp_sends(ip=ip, since=since) >= MAX_SENDS_PER_IP_HOUR
        ):
            raise OtpError("rate_limited", "Too many codes requested. Try again in an hour.", 3600)
        repo.create_otp_challenge(phone_e164, _code_hash(phone_e164, code), ip, now, now + OTP_TTL)
    try:
        sms.send_otp(phone_e164, code)
    except SmsError:
        raise OtpError("sms_failed", "We couldn't send the SMS. Please try again in a minute.") from None


def verify_otp(
    repo: NewTalkRepository,
    phone_e164: str,
    code: str,
    now: datetime.datetime | None = None,
) -> None:
    now = now or _utcnow()
    challenge = repo.latest_open_otp(phone_e164)
    if challenge is None:
        raise OtpError("invalid", "That code isn't right. Request a new one.")
    if challenge.expires_at <= now:
        raise OtpError("expired", "That code has expired. Request a new one.")
    if not repo.claim_otp_attempt(challenge.id, MAX_ATTEMPTS):
        raise OtpError("too_many_attempts", "Too many wrong tries. Request a new code.")
    if not hmac.compare_digest(challenge.code_hash, _code_hash(phone_e164, (code or "").strip())):
        raise OtpError("invalid", "That code isn't right. Check the SMS and try again.")
    if not repo.consume_otp_once(challenge.id, now):
        raise OtpError("invalid", "That code isn't right. Request a new one.")
