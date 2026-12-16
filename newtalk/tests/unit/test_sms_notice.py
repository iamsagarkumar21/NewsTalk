import httpx
import pytest

from newtalk.auth.sms import ConsoleSmsProvider, Msg91Provider, SmsError


def provider(handler, templates=None):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Msg91Provider("AUTHKEY", "otp-tpl", client=client, notice_templates=templates or {"missed_call": "tpl-missed"})


def test_console_provider_records_notices():
    sms = ConsoleSmsProvider()
    sms.send_notice("+919876543210", "missed_call", {"name": "Asha"})
    assert sms.notices == [("+919876543210", "missed_call", {"name": "Asha"})]


def test_msg91_notice_posts_flow_payload_with_authkey_in_header():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authkey"], request.read().decode()
        return httpx.Response(200, json={"type": "success"})

    provider(handler).send_notice("+919876543210", "missed_call", {"name": "Asha"})
    assert seen["url"] == "https://control.msg91.com/api/v5/flow"
    assert seen["auth"] == "AUTHKEY" and "AUTHKEY" not in seen["url"]
    assert '"template_id": "tpl-missed"' in seen["body"] or '"template_id":"tpl-missed"' in seen["body"]
    assert "919876543210" in seen["body"] and "Asha" in seen["body"]


def test_msg91_notice_errors_do_not_leak_the_key():
    with pytest.raises(SmsError) as exc:
        provider(lambda r: httpx.Response(500, text="boom")).send_notice("+919876543210", "missed_call", {})
    assert "AUTHKEY" not in str(exc.value)


def test_unconfigured_template_is_an_error():
    with pytest.raises(SmsError):
        provider(lambda r: httpx.Response(200, json={})).send_notice("+919876543210", "trial_ended", {})
