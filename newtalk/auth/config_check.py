from __future__ import annotations

from newtalk.auth.sms import get_sms_provider
from newtalk.config import settings


def check_production_config() -> None:
    """Fail fast (RuntimeError) on an unsafe production configuration; no-op elsewhere."""
    if settings.APP_ENV != "production":
        return
    get_sms_provider()  # raises for the console provider or missing MSG91 keys
    if not settings.PHONE_HASH_PEPPER:
        raise RuntimeError(
            "PHONE_HASH_PEPPER must be set when APP_ENV=production "
            "(it keys the one-trial-per-phone ledger and must never rotate)"
        )
