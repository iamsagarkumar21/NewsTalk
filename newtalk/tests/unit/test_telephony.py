import httpx
import pytest

from newtalk.telephony.exotel import ExotelProvider
from newtalk.telephony.provider import FakeTelephony, TelephonyError


def provider(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return ExotelProvider(
        "acme",
        "KEY",
        "TOKEN",
        "08012345678",
        "https://newzring.example",
        "s3cret",
        client=client,
    )


def test_place_call_sends_the_documented_request():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content.decode()
        return httpx.Response(
            200, json={"Call": {"Sid": "CA123", "Status": "in-progress"}}
        )

    sid = provider(handler).place_call(
        to_e164="+919876543210", token="tok.sig", attempt_id=42
    )
    assert sid == "CA123"
    assert seen["url"] == "https://api.in.exotel.com/v1/Accounts/acme/Calls/connect"
    assert seen["auth"].startswith("Basic ")
    body = seen["body"]
    for needle in (
        "From=%2B919876543210",
        "CallerId=08012345678",
        "StreamType=bidirectional",
        "ws%2Fexotel%2Ftok.sig",
        "sample-rate%3D16000",
        "CustomField=a%3D42",
        "TimeLimit=330",
        "StatusCallbackEvents%5B%5D=terminal",
        "k%3Ds3cret",
        "wss%3A%2F%2Fnewzring.example",
    ):
        assert needle in body, needle


@pytest.mark.parametrize(
    "status, retryable",
    [(429, True), (500, True), (503, True), (400, False), (401, False), (404, False)],
)
def test_http_errors_are_classified(status, retryable):
    with pytest.raises(TelephonyError) as exc:
        provider(lambda r: httpx.Response(status, text="no")).place_call(
            to_e164="+919876543210", token="t", attempt_id=1
        )
    assert exc.value.retryable is retryable
    assert "TOKEN" not in str(exc.value) and "KEY" not in str(exc.value)


def test_timeout_is_retryable():
    def handler(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(TelephonyError) as exc:
        provider(handler).place_call(to_e164="+919876543210", token="t", attempt_id=1)
    assert exc.value.retryable is True


def test_missing_sid_in_response_is_an_error():
    with pytest.raises(TelephonyError):
        provider(lambda r: httpx.Response(200, json={"oops": 1})).place_call(
            to_e164="+919876543210", token="t", attempt_id=1
        )


def test_fake_records_and_can_fail():
    fake = FakeTelephony()
    assert fake.place_call(to_e164="+919876543210", token="t", attempt_id=1).startswith(
        "CA-fake"
    )
    fake.fail_next = TelephonyError("down", retryable=True)
    with pytest.raises(TelephonyError):
        fake.place_call(to_e164="+919876543210", token="t", attempt_id=2)
    assert len(fake.calls) == 1
