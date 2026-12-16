import datetime

import pytest

from newtalk.auth import otp
from newtalk.auth.sms import ConsoleSmsProvider, SmsError
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

PHONE = "+919876543210"
T0 = datetime.datetime(2026, 12, 8, 6, 0, 0)


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'o.db'}")
    r.create_tables()
    return r


def sec(n):
    return datetime.timedelta(seconds=n)


def test_request_then_verify_succeeds(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    code = sms.sent[-1][1]
    assert len(code) == 6 and code.isdigit()
    otp.verify_otp(repo, PHONE, code, T0 + sec(30))
    with pytest.raises(otp.OtpError) as exc:  # single use
        otp.verify_otp(repo, PHONE, code, T0 + sec(31))
    assert exc.value.code == "invalid"


def test_wrong_code_then_right_code(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    with pytest.raises(otp.OtpError) as exc:
        otp.verify_otp(repo, PHONE, "000000" if sms.sent[-1][1] != "000000" else "111111", T0 + sec(5))
    assert exc.value.code == "invalid"
    otp.verify_otp(repo, PHONE, sms.sent[-1][1], T0 + sec(10))


def test_five_wrong_attempts_lock_even_the_right_code(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    right = sms.sent[-1][1]
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(otp.MAX_ATTEMPTS):
        with pytest.raises(otp.OtpError):
            otp.verify_otp(repo, PHONE, wrong, T0 + sec(5))
    with pytest.raises(otp.OtpError) as exc:
        otp.verify_otp(repo, PHONE, right, T0 + sec(6))
    assert exc.value.code == "too_many_attempts"


def test_expired_code(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    with pytest.raises(otp.OtpError) as exc:
        otp.verify_otp(repo, PHONE, sms.sent[-1][1], T0 + otp.OTP_TTL + sec(1))
    assert exc.value.code == "expired"


def test_resend_cooldown_and_new_code_invalidates_old(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    with pytest.raises(otp.OtpError) as exc:
        otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0 + sec(5))
    assert exc.value.code == "cooldown" and 0 < exc.value.retry_after <= 30
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0 + sec(31))
    old, new = sms.sent[0][1], sms.sent[1][1]
    if old != new:
        with pytest.raises(otp.OtpError):
            otp.verify_otp(repo, PHONE, old, T0 + sec(40))
    otp.verify_otp(repo, PHONE, new, T0 + sec(41))


def test_per_phone_hourly_limit(repo):
    sms = ConsoleSmsProvider()
    for i in range(otp.MAX_SENDS_PER_PHONE_HOUR):
        otp.request_otp(repo, sms, PHONE, f"9.9.9.{i}", T0 + sec(40 * i))
    with pytest.raises(otp.OtpError) as exc:
        otp.request_otp(repo, sms, PHONE, "9.9.9.9", T0 + sec(40 * 3))
    assert exc.value.code == "rate_limited"


def test_per_ip_hourly_limit(repo):
    sms = ConsoleSmsProvider()
    for i in range(otp.MAX_SENDS_PER_IP_HOUR):
        otp.request_otp(repo, sms, f"+9198765432{i:02d}", "5.5.5.5", T0)
    with pytest.raises(otp.OtpError) as exc:
        otp.request_otp(repo, sms, "+919876543299", "5.5.5.5", T0)
    assert exc.value.code == "rate_limited"


def test_sms_failure_surfaces_and_still_counts(repo):
    class Down:
        def send_otp(self, phone, code):
            raise SmsError("down")

    with pytest.raises(otp.OtpError) as exc:
        otp.request_otp(repo, Down(), PHONE, "1.1.1.1", T0)
    assert exc.value.code == "sms_failed"
    assert repo.count_otp_sends(phone=PHONE, since=T0 - sec(1)) == 1


def test_claim_otp_attempt_is_capped_and_atomic(repo):
    repo.create_otp_challenge(PHONE, "h", "1.1.1.1", T0, T0 + otp.OTP_TTL)
    cid = repo.latest_open_otp(PHONE).id
    results = [repo.claim_otp_attempt(cid, 3) for _ in range(5)]
    assert results == [True, True, True, False, False]
    assert repo.latest_open_otp(PHONE).attempts == 3
    assert repo.claim_otp_attempt(999999, 3) is False  # unknown id


def test_consume_otp_once_only_succeeds_once(repo):
    repo.create_otp_challenge(PHONE, "h", "1.1.1.1", T0, T0 + otp.OTP_TTL)
    cid = repo.latest_open_otp(PHONE).id
    assert repo.consume_otp_once(cid, T0) is True
    assert repo.consume_otp_once(cid, T0) is False
    assert repo.claim_otp_attempt(cid, 5) is False  # consumed challenges take no attempts


def test_correct_code_on_fifth_attempt_still_works(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    right = sms.sent[-1][1]
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(otp.MAX_ATTEMPTS - 1):
        with pytest.raises(otp.OtpError):
            otp.verify_otp(repo, PHONE, wrong, T0 + sec(5))
    otp.verify_otp(repo, PHONE, right, T0 + sec(6))


# --- concurrency regressions (file-backed SQLite, real threads) ---

from concurrent.futures import ThreadPoolExecutor


def _run_parallel(fn, n):
    def call(_):
        try:
            return fn()
        except otp.OtpError as err:
            return err

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(call, range(n)))


def test_parallel_request_otp_respects_cooldown_and_hourly_cap(repo):
    sms = ConsoleSmsProvider()
    results = _run_parallel(lambda: otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0), 40)
    assert len(sms.sent) <= otp.MAX_SENDS_PER_PHONE_HOUR
    assert len(sms.sent) == 1  # identical timestamps: everything after the first is inside the cooldown
    assert repo.count_otp_sends(phone=PHONE, since=T0 - sec(1)) == 1
    assert sum(1 for r in results if r is None) == 1


def test_parallel_wrong_guesses_never_exceed_attempt_cap(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    right = sms.sent[-1][1]
    wrong = "000000" if right != "000000" else "111111"
    results = _run_parallel(lambda: otp.verify_otp(repo, PHONE, wrong, T0 + sec(5)), 40)
    invalid = [r for r in results if isinstance(r, otp.OtpError) and r.code == "invalid"]
    assert len(invalid) <= otp.MAX_ATTEMPTS
    assert repo.latest_open_otp(PHONE).attempts == otp.MAX_ATTEMPTS
    with pytest.raises(otp.OtpError) as exc:
        otp.verify_otp(repo, PHONE, right, T0 + sec(6))
    assert exc.value.code == "too_many_attempts"


def test_parallel_correct_verifies_succeed_exactly_once(repo):
    sms = ConsoleSmsProvider()
    otp.request_otp(repo, sms, PHONE, "1.1.1.1", T0)
    right = sms.sent[-1][1]
    results = _run_parallel(lambda: otp.verify_otp(repo, PHONE, right, T0 + sec(5)), 10)
    assert sum(1 for r in results if r is None) == 1
