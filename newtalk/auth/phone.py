from __future__ import annotations

import hashlib
import hmac
import re

from newtalk.config import settings

_NON_DIGIT = re.compile(r"[^0-9]")
_IN_MOBILE = re.compile(r"^[6-9][0-9]{9}$")


def normalize_in_phone(raw: str) -> str:
    digits = _NON_DIGIT.sub("", raw or "")
    if digits.startswith("0091"):
        digits = digits[4:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if not _IN_MOBILE.match(digits):
        raise ValueError("Enter a valid 10-digit Indian mobile number")
    return "+91" + digits


def mask_phone(e164: str) -> str:
    return f"+91 ••••• ••{e164[-3:]}"


def phone_hash(e164: str) -> str:
    secret = settings.PHONE_HASH_PEPPER or settings.SESSION_SECRET
    if not secret:
        raise RuntimeError("PHONE_HASH_PEPPER or SESSION_SECRET must be configured")
    return hmac.new(secret.encode(), f"phone:{e164}".encode(), hashlib.sha256).hexdigest()
