import pytest

from newtalk.auth.config_check import check_production_config
from newtalk.config import settings


@pytest.fixture(autouse=True)
def _base(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", "pepper")
    monkeypatch.setattr(settings, "MSG91_AUTHKEY", "k")
    monkeypatch.setattr(settings, "MSG91_OTP_TEMPLATE_ID", "t")


def test_non_production_is_a_noop(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "SMS_PROVIDER", "console")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    check_production_config()


def test_production_with_console_sms_fails(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SMS_PROVIDER", "console")
    with pytest.raises(RuntimeError):
        check_production_config()


def test_production_requires_pepper(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SMS_PROVIDER", "msg91")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    with pytest.raises(RuntimeError, match="PHONE_HASH_PEPPER"):
        check_production_config()


def test_production_msg91_with_keys_and_pepper_passes(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SMS_PROVIDER", "msg91")
    check_production_config()
