import httpx
import pytest

from newtalk.auth import sms
from newtalk.config import settings


def test_console_provider_records_and_masks_in_logs(caplog):
    provider = sms.ConsoleSmsProvider()
    with caplog.at_level("WARNING"):
        provider.send_otp("+919876543210", "123456")
    assert provider.sent == [("+919876543210", "123456")]
    assert "+919876543210" not in caplog.text and "123456" in caplog.text


def _msg91(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return sms.Msg91Provider("KEY123", "tpl-1", client=client)


def test_msg91_sends_expected_request():
    seen = {}

    def handler(request: httpx.Request):
        seen["request"] = request
        return httpx.Response(200, json={"type": "success", "request_id": "abc"})

    _msg91(handler).send_otp("+919876543210", "654321")
    request = seen["request"]
    url = str(request.url)
    assert request.method == "POST"
    assert url.startswith("https://control.msg91.com/api/v5/otp?")
    assert "template_id=tpl-1" in url and "mobile=919876543210" in url
    assert "otp=654321" in url and "otp_expiry=5" in url
    # the auth key travels in a header, never in the URL (URLs end up in logs)
    assert request.headers["authkey"] == "KEY123"
    assert "KEY123" not in url


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(401, json={"type": "error", "message": "Auth Key missing"}),
        httpx.Response(200, json={"type": "error", "message": "bad"}),
        httpx.Response(200, json={"message": "Invalid authkey", "code": "201"}),
        httpx.Response(200, text="not json"),
    ],
)
def test_msg91_failure_raises_without_leaking_key(response):
    provider = _msg91(lambda request: response)
    with pytest.raises(sms.SmsError) as exc:
        provider.send_otp("+919876543210", "654321")
    assert "KEY123" not in str(exc.value)
    assert "control.msg91.com" not in str(exc.value)


def test_msg91_network_error_is_sms_error():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(sms.SmsError) as exc:
        _msg91(handler).send_otp("+919876543210", "654321")
    assert "KEY123" not in str(exc.value)


def test_factory_rules(monkeypatch):
    monkeypatch.setattr(settings, "SMS_PROVIDER", "console")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    assert isinstance(sms.get_sms_provider(), sms.ConsoleSmsProvider)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(RuntimeError, match="production"):
        sms.get_sms_provider()
    monkeypatch.setattr(settings, "SMS_PROVIDER", "msg91")
    monkeypatch.setattr(settings, "MSG91_AUTHKEY", None)
    with pytest.raises(RuntimeError, match="MSG91"):
        sms.get_sms_provider()


def test_msg91_send_does_not_log_phone_or_otp(caplog):
    import logging

    logging.basicConfig(level=logging.INFO)  # as daily_job does
    provider = _msg91(lambda request: httpx.Response(200, json={"type": "success"}))
    with caplog.at_level(logging.INFO):
        provider.send_otp("+919876543210", "654321")
    assert "919876543210" not in caplog.text and "654321" not in caplog.text
