# NewzRing Part 4 — Exotel Phone Calls, Scheduler Switch and Launch Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Prerequisites (do not start before these are true)
1. **Part 1 merged** (phone identity, `is_entitled`, `SmsProvider`, `product.py`) and **Part 3 merged** (`PhoneTransport`, `PacedSender`, `BargeInPolicy`, `SessionTimings`, `CallMetrics`, `PcmTTS`).
   Check: `git log --oneline | head` shows both, and `.venv/bin/python -m pytest newtalk/tests/unit -q` is green.
2. **Owner has finished the long-lead items** (spec §7): Exotel account + KYC + an outbound ExoPhone + **voice streaming enabled** + our server IP allow-listed; MSG91 DLT templates approved for *missed call* and *trial ended* SMS; domain + VPS with public HTTPS; Deepgram paid key; a paid LLM key. Task 0 needs real Exotel credentials; Tasks 1–9 use fakes only.
3. Part 2 (landing) is independent and does not block this part.

## Session kickoff prompt (paste this into a fresh session)

> Read `docs/superpowers/specs/2026-12-08-newzring-production-design.md` and then
> `docs/superpowers/plans/2026-12-08-newzring-part4-exotel-and-launch.md`. Run Task 0 (Exotel spike) only if the owner has
> put Exotel credentials in `newtalk/.env`; otherwise start at Task 1 and treat "Verified facts" as assumptions that Task 0 must
> confirm before launch. Execute with TDD (superpowers:test-driven-development), commit after each task, and stop at "Definition of done".
> Never print API keys, tokens or full phone numbers; never touch the real `newtalk.db`; **while developing, never place a call to any number
> except the owner's own test numbers**.

**Goal:** Replace Telegram/browser delivery with real outbound phone calls: the scheduler dials each verified, consenting, in-trial user at their
time via Exotel, Jiya runs the Part 3 voice engine over the Exotel media stream, missed calls retry once and fall back to an SMS, "press 9" opts
out, and the whole system is deployable, observable and cost-guarded.

**Architecture:** `telephony/` (provider interface, Exotel REST client, fake), `can_dial()` (single source of truth for who may be called),
`voice/exotel_call.py` (WebSocket `/ws/exotel/{token}` implementing `PhoneLine`), `telephony/status.py` (call-status webhook), a rewritten
`scheduler/ring.py` (assemble → dial → retry once → SMS), SMS notices through the Part 1 `SmsProvider`, plus deployment/observability files.
Telegram is deleted.

**Tech Stack:** FastAPI WebSockets, httpx (Exotel REST; tests use `MockTransport`), existing Deepgram STT + edge-tts via Part 3, Docker + Caddy, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-08-newzring-production-design.md` (sections 4, 7, 8).

## Verified facts about Exotel (from the docs on 2026-12-08 — Task 0 re-verifies them with a real call)
- Dial-out: `POST https://api.in.exotel.com/v1/Accounts/{SID}/Calls/connect`, HTTP Basic (`API_KEY:API_TOKEN`), form fields `From` (**the number being dialed**, E.164), `CallerId` (our ExoPhone), `StreamUrl` (`wss://…`, ≤ 600 chars), `StreamType=bidirectional`, optional `StatusCallback`, `StatusCallbackEvents[]=terminal`, `StatusCallbackContentType=application/json`, `TimeLimit` (≤ 14400), `CustomField` (≤ 128 chars). Response: `{"Call": {"Sid": "...", "Status": "in-progress", ...}}`. API rate limit: 200 requests/minute.
- WebSocket events from Exotel: `connected`; `start` (`stream_sid`, `start.call_sid`, `start.custom_parameters`, `start.media_format.sample_rate`); `media` (`media.payload` base64 PCM s16le mono, ~100 ms); `dtmf` (`dtmf.digit`); `mark` (`mark.name`, echoed when earlier audio finished playing); `stop` (`stop.reason`: `stopped` | `callended`).
- To Exotel: `{"event":"media","stream_sid":…,"media":{"payload":b64}}` (3 200–100 000 bytes, multiple of 320), `{"event":"mark",…,"mark":{"name":…}}`, `{"event":"clear","stream_sid":…}` (drops audio not yet played).
- Audio is raw PCM linear16; default 8 kHz; `?sample-rate=16000` on the stream URL selects 16 kHz.
- Query parameters on `StreamUrl` may be stripped on outbound calls → **the one-time call token goes in the URL path**, and `CustomField` carries the attempt id.
- Status callback JSON fields: `CallSid`, `Status` (`completed|failed|busy|no-answer`), `ConversationDuration`, `CustomField`, `EventType`.
- Not documented (must be confirmed with Exotel): concurrency limit, per-minute price, whether closing the WebSocket hangs up the call, a call-termination API.

## Global Constraints
- A number is dialed **only** through `can_dial()` (verified phone + consent + entitlement + not paused + inside 07:00–21:00 local + `CALLS_ENABLED=1`). No other code path may call `telephony.place_call`.
- Hard limits: one scheduled attempt + at most one retry (10 min later) per user per local day, then one SMS; test calls ≤ `TEST_CALLS_PER_DAY` (2); call length ≤ `CALL_MAX_SECONDS` (300) enforced by the session **and** by Exotel `TimeLimit = 330`.
- Phone numbers appear in logs only masked (`+91 ••••• ••210`); secrets never in logs or exception text.
- Status webhook requires `?k=<EXOTEL_STATUS_SECRET>` (constant-time compare); the stream endpoint requires the single-use signed call token in the path.
- Unit tests use fakes (`FakeTelephony`, `httpx.MockTransport`, `ScriptedTTS`, in-memory/`tmp_path` SQLite); no test dials a real number.
- Telegram code, settings, docs and tests are removed in this part.

## Review Focus
- Process restart at the call minute / duplicate ticks → exactly one dial per (user, local date, slot).
- Exotel timeouts, 429, 5xx → retried on later ticks within the 15-minute grace; 400 (bad number) → `failed`, never retried, no SMS spam.
- Status webhook arrives twice, late, out of order, before the WebSocket connects, for an unknown `CallSid`, or with a wrong secret → idempotent / 401, never a crash.
- User answers but briefing is missing or the live-call cap is full → attempt `failed`, socket closed cleanly, no retry loop.
- Caller hangs up mid-sentence (`stop` or socket close) → session, STT task and TTS prefetch tasks are cleaned up; attempt ends in the right state; no leaked tasks.
- Press 9 → user is paused immediately in the DB, polite confirmation spoken, call ends, no call tomorrow.
- Trial ends the day a call is scheduled → no call, exactly one "trial ended" SMS.
- Kill switch `CALLS_ENABLED=0` and an exhausted daily-minutes budget stop new dials without stopping the app.
- Logs never contain an unmasked `+91` number (filter test).

## File Structure
| File | Responsibility |
|---|---|
| `newtalk/telephony/__init__.py`, `provider.py` (new) | `TelephonyProvider`, `TelephonyError`, `FakeTelephony` |
| `newtalk/telephony/exotel.py` (new) | `ExotelProvider`, `get_telephony()` |
| `newtalk/telephony/dial_policy.py` (new) | `can_dial`, `DialDecision` |
| `newtalk/telephony/status.py` (new) | Status webhook `/telephony/exotel/status` |
| `newtalk/voice/exotel_call.py` (new) | `ExotelLine`, WebSocket `/ws/exotel/{token}`, `build_session` |
| `newtalk/scheduler/ring.py` | Rewritten: assemble → dial → retry once → SMS; `start_test_call` dials |
| `newtalk/auth/sms.py` | `send_notice` on both providers |
| `newtalk/db/{models,migrations,repository}.py` | `provider_call_id`, `duration_s`, `trial_end_notified_at`, helpers (migration v5) |
| `newtalk/api/routes.py`, `newtalk/web/app.js` | "Call me now" dials the phone; paused banner |
| `newtalk/scheduler/daily_job.py` | Routers, tick wiring, `/healthz`, Telegram removal |
| `newtalk/observability.py` (new) | Phone-masking log filter, JSON logging |
| `Dockerfile`, `docker-compose.yml`, `deploy/Caddyfile`, `.github/workflows/ci.yml`, `requirements-prod.txt` | Deployment and CI |
| `docs/RUNBOOK.md`, `docs/LAUNCH_CHECKLIST.md`, `scripts/exotel_spike.py`, `scripts/call_report.py` | Operations |

---

### Task 0: Exotel spike with a real call (human-in-the-loop, about 1 hour)

**Needs:** `EXOTEL_SID`, `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `EXOTEL_CALLER_ID` in `newtalk/.env`; a public `wss://` URL to this machine (Cloudflare Tunnel or ngrok); the **owner's own** phone number as `SPIKE_TO`.
**Files:** Create `scripts/exotel_spike.py`, `docs/superpowers/notes/2026-12-exotel-spike.md`.

- [ ] **Step 1:** Write `scripts/exotel_spike.py`: a tiny FastAPI app with `WebSocket /ws/spike/{n}` that **logs every inbound event type and the full `start` event**, echoes inbound `media` back after 1 s, sends a `mark` after the first echo and a `clear` after 5 s; plus a `__main__` that starts it with uvicorn and places the call with `httpx.post(".../Calls/connect", data={...}, auth=(key, token))` using `StreamUrl=wss://<tunnel>/ws/spike/1?sample-rate=16000&probe=hello`, `StatusCallbackEvents[]=terminal`, `TimeLimit=60`, `CustomField=a=spike`. Never commit its raw output (it contains phone numbers).
- [ ] **Step 2:** Run it, answer, speak ~10 s, hang up once; run again and let it time out. Record in the notes file, each as value/yes/no: (a) exact `start.media_format`; (b) does `?sample-rate=16000` yield 16 kHz; (c) does `probe=hello` reach `custom_parameters`; (d) is the echo clean at 100 ms frames; (e) is `mark` echoed and when; (f) does `clear` silence queued audio and how much queued audio still plays; (g) **does closing the WebSocket from our side hang up the call**; (h) status-callback payload (JSON vs form, field names, delay); (i) pickup → first-audio delay; (j) concurrency/price info from the dashboard or Exotel support.
- [ ] **Step 3:** Where reality differs from "Verified facts", fix this plan's Tasks 1, 3 and 4 **before** coding them (interfaces stay; only field names/URLs can change). If closing the socket does **not** hang up, add `hangup(call_sid)` to `ExotelProvider` using Exotel's call-termination API and call it from `ExotelLine.hangup`.
- [ ] **Step 4:** Commit only the notes: `git add docs/superpowers/notes && git commit -m "docs: exotel spike findings"`.

---

### Task 1: Telephony provider interface and Exotel REST client

**Files:**
- Create: `newtalk/telephony/__init__.py` (empty), `provider.py`, `exotel.py`
- Modify: `newtalk/config/settings.py`
- Test: `newtalk/tests/unit/test_telephony.py`

**Interfaces:**
- Produces: `TelephonyError(message, retryable: bool)`; `TelephonyProvider` Protocol: `place_call(*, to_e164: str, token: str, attempt_id: int) -> str` (returns the provider call id); `FakeTelephony` (`.calls`, `.fail_next`, ids `"CA-fake-<n>"`); `ExotelProvider(sid, api_key, api_token, caller_id, public_base_url, status_secret, base_url="https://api.in.exotel.com", client=None)` with `stream_url(token, sample_rate=16000)`; `get_telephony() -> TelephonyProvider | None`.
- Settings added (`newtalk/config/settings.py`): `TELEPHONY_PROVIDER` (default `none`), `EXOTEL_SID`, `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `EXOTEL_CALLER_ID`, `EXOTEL_STATUS_SECRET`, `CALLS_ENABLED` (`os.getenv("CALLS_ENABLED","1")=="1"`), `MAX_PHONE_CALLS` (int, default 10), `MAX_DAILY_CALL_MINUTES` (int, default 600), `ALLOW_BROWSER_CALL` (`"0"` default → bool).

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_telephony.py
import httpx
import pytest

from newtalk.telephony.exotel import ExotelProvider
from newtalk.telephony.provider import FakeTelephony, TelephonyError


def provider(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return ExotelProvider(
        "acme", "KEY", "TOKEN", "08012345678", "https://newzring.example", "s3cret", client=client
    )


def test_place_call_sends_the_documented_request():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"Call": {"Sid": "CA123", "Status": "in-progress"}})

    sid = provider(handler).place_call(to_e164="+919876543210", token="tok.sig", attempt_id=42)
    assert sid == "CA123"
    assert seen["url"] == "https://api.in.exotel.com/v1/Accounts/acme/Calls/connect"
    assert seen["auth"].startswith("Basic ")
    body = seen["body"]
    for needle in ("From=%2B919876543210", "CallerId=08012345678", "StreamType=bidirectional",
                   "ws%2Fexotel%2Ftok.sig", "sample-rate%3D16000", "CustomField=a%3D42", "TimeLimit=330",
                   "StatusCallbackEvents%5B%5D=terminal", "k%3Ds3cret", "wss%3A%2F%2Fnewzring.example"):
        assert needle in body, needle


@pytest.mark.parametrize(
    "status, retryable", [(429, True), (500, True), (503, True), (400, False), (401, False), (404, False)]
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
    assert fake.place_call(to_e164="+919876543210", token="t", attempt_id=1).startswith("CA-fake")
    fake.fail_next = TelephonyError("down", retryable=True)
    with pytest.raises(TelephonyError):
        fake.place_call(to_e164="+919876543210", token="t", attempt_id=2)
    assert len(fake.calls) == 1
```

- [ ] **Step 2: Run → FAIL** — `.venv/bin/python -m pytest newtalk/tests/unit/test_telephony.py -q`.
- [ ] **Step 3: Implement**

```python
# newtalk/telephony/provider.py
from __future__ import annotations

from typing import Protocol


class TelephonyError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class TelephonyProvider(Protocol):
    def place_call(self, *, to_e164: str, token: str, attempt_id: int) -> str: ...


class FakeTelephony:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_next: TelephonyError | None = None

    def place_call(self, *, to_e164: str, token: str, attempt_id: int) -> str:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        self.calls.append({"to": to_e164, "token": token, "attempt_id": attempt_id})
        return f"CA-fake-{len(self.calls)}"
```

```python
# newtalk/telephony/exotel.py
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
        self, sid, api_key, api_token, caller_id, public_base_url, status_secret,
        base_url: str = "https://api.in.exotel.com", client: httpx.Client | None = None,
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
            raise TelephonyError(f"exotel unreachable: {type(exc).__name__}", retryable=True) from None
        if response.status_code == 429 or response.status_code >= 500:
            raise TelephonyError(f"exotel error HTTP {response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise TelephonyError(f"exotel rejected the call (HTTP {response.status_code})", retryable=False)
        try:
            return response.json()["Call"]["Sid"]
        except (ValueError, KeyError, TypeError):
            raise TelephonyError("exotel response had no call id", retryable=True) from None


def get_telephony() -> TelephonyProvider | None:
    if settings.TELEPHONY_PROVIDER != "exotel":
        return None
    needed = ("EXOTEL_SID", "EXOTEL_API_KEY", "EXOTEL_API_TOKEN", "EXOTEL_CALLER_ID", "EXOTEL_STATUS_SECRET")
    missing = [name for name in needed if not getattr(settings, name)]
    if missing:
        raise RuntimeError("missing Exotel settings: " + ", ".join(missing))
    if not (settings.PUBLIC_BASE_URL or "").startswith("https://"):
        raise RuntimeError("PUBLIC_BASE_URL must be an https:// URL for Exotel")
    return ExotelProvider(
        settings.EXOTEL_SID, settings.EXOTEL_API_KEY, settings.EXOTEL_API_TOKEN,
        settings.EXOTEL_CALLER_ID, settings.PUBLIC_BASE_URL, settings.EXOTEL_STATUS_SECRET,
    )
```
  If Task 0 found different request fields, change `place_call` and its test together.
- [ ] **Step 4: Run → PASS.** **Step 5: Commit** — `git add newtalk/telephony newtalk/config/settings.py newtalk/tests/unit/test_telephony.py && git commit -m "feat(telephony): provider interface, Exotel REST client and fake"`

---

### Task 2: `can_dial` — the only gate to a ringing phone

**Files:** Create `newtalk/telephony/dial_policy.py`; Test `newtalk/tests/unit/test_dial_policy.py`.

**Interfaces:**
- Consumes: `is_entitled` (Part 1), `product.CALL_WINDOW_START/END`.
- Produces: `DialDecision(ok: bool, reason: str)`; `can_dial(user, profile, now: datetime (aware), *, calls_enabled: bool = True, check_window: bool = True) -> DialDecision`. Reasons, evaluated in exactly this order: `kill_switch`, `no_profile`, `no_phone`, `unverified`, `no_consent`, `paused`, `not_entitled`, `outside_window`; ok → reason `""`.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_dial_policy.py
import datetime
from types import SimpleNamespace

import pytest

from newtalk.telephony.dial_policy import can_dial

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 8, 2, 0, tzinfo=UTC)  # 07:30 IST


def user(**kw):
    base = dict(phone_e164="+919876543210", phone_verified_at=datetime.datetime(2026, 12, 1), plan="trial",
                trial_started_at=datetime.datetime(2026, 12, 7), trial_ends_at=datetime.datetime(2026, 12, 12))
    base.update(kw)
    return SimpleNamespace(**base)


def profile(**kw):
    base = dict(consented_at=datetime.datetime(2026, 12, 7), paused=0, timezone="Asia/Kolkata")
    base.update(kw)
    return SimpleNamespace(**base)


def test_all_conditions_met():
    assert can_dial(user(), profile(), NOW).ok


@pytest.mark.parametrize(
    "u, p, kwargs, reason",
    [
        (user(), profile(), {"calls_enabled": False}, "kill_switch"),
        (user(), None, {}, "no_profile"),
        (user(phone_e164=None), profile(), {}, "no_phone"),
        (user(phone_verified_at=None), profile(), {}, "unverified"),
        (user(), profile(consented_at=None), {}, "no_consent"),
        (user(), profile(paused=1), {}, "paused"),
        (user(trial_ends_at=datetime.datetime(2026, 12, 8, 1, 0)), profile(), {}, "not_entitled"),
        (user(trial_started_at=None, trial_ends_at=None), profile(), {}, "not_entitled"),
    ],
)
def test_each_condition_blocks(u, p, kwargs, reason):
    decision = can_dial(u, p, NOW, **kwargs)
    assert not decision.ok and decision.reason == reason


def test_call_window_is_local_time_and_can_be_skipped_for_preassembly():
    early = datetime.datetime(2026, 12, 7, 23, 45, tzinfo=UTC)  # 05:15 IST
    assert can_dial(user(), profile(), early).reason == "outside_window"
    assert can_dial(user(), profile(), early, check_window=False).ok
    late = datetime.datetime(2026, 12, 8, 15, 30, tzinfo=UTC)  # 21:00 IST exactly
    assert can_dial(user(), profile(), late).reason == "outside_window"
    edge = datetime.datetime(2026, 12, 8, 1, 30, tzinfo=UTC)  # 07:00 IST exactly
    assert can_dial(user(), profile(), edge).ok


def test_owner_plan_never_needs_a_trial():
    assert can_dial(user(plan="owner", trial_started_at=None, trial_ends_at=None), profile(), NOW).ok
```
- [ ] **Step 2: Run → FAIL. Step 3: Implement**

```python
# newtalk/telephony/dial_policy.py
from __future__ import annotations

import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from newtalk.accounts.entitlement import is_entitled
from newtalk.config.product import CALL_WINDOW_END, CALL_WINDOW_START


@dataclass(frozen=True)
class DialDecision:
    ok: bool
    reason: str = ""


def _t(text: str) -> datetime.time:
    hour, minute = text.split(":")
    return datetime.time(int(hour), int(minute))


def can_dial(
    user, profile, now: datetime.datetime, *, calls_enabled: bool = True, check_window: bool = True
) -> DialDecision:
    if not calls_enabled:
        return DialDecision(False, "kill_switch")
    if profile is None or user is None:
        return DialDecision(False, "no_profile")
    if not user.phone_e164:
        return DialDecision(False, "no_phone")
    if user.phone_verified_at is None:
        return DialDecision(False, "unverified")
    if not profile.consented_at:
        return DialDecision(False, "no_consent")
    if profile.paused:
        return DialDecision(False, "paused")
    if not is_entitled(user, now.astimezone(datetime.timezone.utc).replace(tzinfo=None)):
        return DialDecision(False, "not_entitled")
    if check_window:
        local = now.astimezone(ZoneInfo(profile.timezone)).time()
        if not (_t(CALL_WINDOW_START) <= local < _t(CALL_WINDOW_END)):
            return DialDecision(False, "outside_window")
    return DialDecision(True, "")
```
- [ ] **Step 4: Run → PASS.** **Step 5: Commit** — `git add newtalk/telephony/dial_policy.py newtalk/tests/unit/test_dial_policy.py && git commit -m "feat(telephony): can_dial policy gate"`

---

### Task 3: DB additions, Exotel WebSocket endpoint, `ExotelLine`

**Files:**
- Modify: `newtalk/db/models.py`, `newtalk/db/migrations.py`, `newtalk/db/repository.py`, `newtalk/scheduler/daily_job.py` (include router)
- Create: `newtalk/voice/exotel_call.py`
- Test: `newtalk/tests/unit/test_exotel_call.py`, plus a migration/repo test appended to `newtalk/tests/unit/test_phone_repo.py`

**Interfaces:**
- DB (migration **v5**): `call_attempts.provider_call_id` (String, indexed), `call_attempts.duration_s` (Integer), `users.trial_end_notified_at` (DateTime). Repository: `get_attempt(attempt_id)`, `get_attempt_by_provider_id(call_sid)`, `count_dialing_since(since)`; `update_call_attempt` and `update_attempts_for_briefing` must accept these new columns (read both; if they whitelist fields, widen them; if they `setattr` generically, nothing to do).
- Produces: `ExotelLine(ws, stream_sid, sample_rate)` implementing `PhoneLine`; monkeypatchable `build_session(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics) -> (session, transport)`; `router` with `WebSocket /ws/exotel/{token}`.
- Endpoint behaviour: accept; redeem token (`redeem_call_token`; invalid → close 4401); load profile + briefing (mismatch → attempt `failed`, close 4404); wait for `start` (read `stream_sid`, `start.call_sid`, `start.media_format.sample_rate`, default 16000), store `provider_call_id`, mark the attempt `answered`; if live calls ≥ `MAX_PHONE_CALLS` → attempt `failed (capacity)` and close; else build the session and start `_stt_loop`, `_run_briefing`, `_call_limit_watch`, `_idle_watch`; loop: `media` → `session.feed_audio`, `mark` → `transport.on_mark`, `dtmf` → `session.on_dtmf`, `stop` or disconnect → finish; `finally`: stop session, cancel tasks, close, attempt → `completed` (finished briefing/Q&A/closed itself) or `answered`, store `duration_s`, `emit_metrics`. Opt-out callback = `repo.set_paused(user_id, True)`.

- [ ] **Step 1: Models + migration + repository helpers.** Add the three columns to `models.py`; add `_migration_v5_phone_calls` (guarded `ALTER TABLE ... ADD COLUMN` using `PRAGMA table_info`, then `CREATE INDEX IF NOT EXISTS ix_call_attempts_provider_call_id ON call_attempts(provider_call_id)`), register `(5, "phone_calls", ...)`. Add the helpers:

```python
    def get_attempt(self, attempt_id: int) -> CallAttempt | None:
        with self.session_scope() as session:
            return session.get(CallAttempt, attempt_id)

    def get_attempt_by_provider_id(self, call_sid: str) -> CallAttempt | None:
        with self.session_scope() as session:
            return session.query(CallAttempt).filter_by(provider_call_id=call_sid).first()

    def count_dialing_since(self, since: datetime.datetime) -> int:
        with self.session_scope() as session:
            return session.query(CallAttempt).filter(
                CallAttempt.status.in_(("dialing", "answered")), CallAttempt.rung_at >= since
            ).count()
```
  Test (append to `test_phone_repo.py`): after `create_tables()` on a fresh DB `PRAGMA table_info(call_attempts)` has `provider_call_id` and `duration_s`; running `migrate(engine)` twice raises nothing; the three helpers return what they should (create an attempt via `claim_call_slot`, set `provider_call_id`, fetch it back).

- [ ] **Step 2: Write the failing WebSocket test**

```python
# newtalk/tests/unit/test_exotel_call.py
import base64
import datetime
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import security
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.tests.unit.phone_harness import ScriptedTTS
from newtalk.voice import exotel_call, session as session_mod
from newtalk.voice.barge_in import BargeInPolicy
from newtalk.voice.clock import RealClock
from newtalk.voice.phone_transport import PhoneTransport
from newtalk.voice.timings import SessionTimings


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "MAX_PHONE_CALLS", 2)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'e.db'}")
    r.create_tables()
    return r


@pytest.fixture
def world(repo, monkeypatch):
    user, _ = repo.get_or_create_phone_user("+919876543210", datetime.datetime(2026, 12, 1))
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language="en", call_time="07:30")
    repo.set_consent(user.id, True)
    briefing = repo.create_briefing("Sensex fell today. " * 30, 100, story_count=1, user_id=user.id)
    repo.claim_call_slot(user.id, datetime.date(2026, 12, 8), "scheduled", briefing.id)
    token = security.issue_call_token(repo, user.id, briefing.id)

    def fake_build(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics):
        clock = RealClock()
        transport = PhoneTransport(line, clock)
        tts = ScriptedTTS(clock, synth_s=0.0, sec_per_char=0.02, rate=rate)
        session = session_mod.JiyaSession(
            transport, repo, user_id=token_row.user_id, language="en", call_name="Asha", tts=tts,
            external_stt=True, prefetch_window=2, min_chunk_chars=150, clock=clock,
            timings=SessionTimings(call_max_s=30, wrapup_s=25, idle_prompt_s=5, idle_goodbye_s=5),
            barge_policy=BargeInPolicy(), on_opt_out=on_opt_out, metrics=metrics,
        )
        transport.bind(session)
        return session, transport

    monkeypatch.setattr(exotel_call, "build_session", fake_build)
    app = FastAPI()
    app.include_router(exotel_call.router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    monkeypatch.setattr(exotel_call, "get_repo", lambda: repo)
    return {"client": TestClient(app), "token": token, "user": user}


def read_until(ws, kinds, limit=300):
    seen = []
    for _ in range(limit):
        message = json.loads(ws.receive_text())
        seen.append(message)
        if message["event"] in kinds:
            return seen
    raise AssertionError(f"never saw {kinds}")


def start_event(sid="MZ1", call="CA1", rate=16000):
    return json.dumps({"event": "start", "stream_sid": sid, "start": {
        "stream_sid": sid, "call_sid": call,
        "media_format": {"encoding": "audio/x-raw", "sample_rate": str(rate), "bit_rate": "16"}}})


def test_bad_token_is_rejected(world):
    with pytest.raises(Exception):
        with world["client"].websocket_connect("/ws/exotel/not.valid") as ws:
            ws.receive_text()


def test_call_streams_media_frames_and_marks_attempt_answered(world, repo):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(json.dumps({"event": "connected"}))
        ws.send_text(start_event())
        media = [e for e in read_until(ws, {"media"}) if e["event"] == "media"][0]
        assert media["stream_sid"] == "MZ1"
        assert len(base64.b64decode(media["media"]["payload"])) == 3200
        ws.send_text(json.dumps({"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "callended"}}))
    attempt = repo.get_call_attempt(world["user"].id, datetime.date(2026, 12, 8), "scheduled")
    assert attempt.provider_call_id == "CA1" and attempt.status in ("answered", "completed")
    assert attempt.answered_at is not None


def test_token_is_single_use(world):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        ws.send_text(json.dumps({"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "stopped"}}))
    with pytest.raises(Exception):
        with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
            ws.receive_text()


def test_dtmf_9_pauses_the_user_and_the_server_hangs_up(world, repo):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        read_until(ws, {"media"})
        ws.send_text(json.dumps({"event": "dtmf", "stream_sid": "MZ1", "dtmf": {"digit": "9", "duration": "100"}}))
        read_until(ws, {"clear"})
        with pytest.raises(Exception):  # then the server closes the socket (hang up)
            for _ in range(600):
                ws.receive_text()
    assert repo.get_profile(world["user"].id).paused == 1


def test_unknown_dtmf_digits_are_ignored(world):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        read_until(ws, {"media"})
        ws.send_text(json.dumps({"event": "dtmf", "stream_sid": "MZ1", "dtmf": {"digit": "5", "duration": "100"}}))
        read_until(ws, {"media"})
        ws.send_text(json.dumps({"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "callended"}}))
```
  (Starlette's `TestClient` WebSocket is synchronous; if a test is slow because pacing is real-time, shrink `sec_per_char`/timings — never mock the clock here, the endpoint uses `RealClock`.)

- [ ] **Step 3: Run → FAIL.**
- [ ] **Step 4: Implement `newtalk/voice/exotel_call.py`**

```python
# newtalk/voice/exotel_call.py
from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from newtalk.api.security import get_repo, redeem_call_token
from newtalk.config import settings
from newtalk.config.product import CALL_MAX_SECONDS, CALL_WRAPUP_SECONDS, PHONE_SAMPLE_RATE
from newtalk.voice.barge_in import BargeInPolicy
from newtalk.voice.clock import RealClock
from newtalk.voice.metrics import CallMetrics, emit_metrics
from newtalk.voice.phone_transport import PhoneTransport
from newtalk.voice.session import JiyaSession
from newtalk.voice.timings import SessionTimings
from newtalk.voice.tts_providers import tts_for

logger = logging.getLogger(__name__)
router = APIRouter()
_live = 0


class ExotelLine:
    def __init__(self, ws: WebSocket, stream_sid: str, sample_rate: int):
        self.ws, self.stream_sid, self.sample_rate = ws, stream_sid, sample_rate

    async def send_frame(self, pcm: bytes) -> None:
        payload = base64.b64encode(pcm).decode("ascii")
        await self.ws.send_text(json.dumps(
            {"event": "media", "stream_sid": self.stream_sid, "media": {"payload": payload}}))

    async def send_mark(self, name: str) -> None:
        await self.ws.send_text(json.dumps(
            {"event": "mark", "stream_sid": self.stream_sid, "mark": {"name": name}}))

    async def send_clear(self) -> None:
        await self.ws.send_text(json.dumps({"event": "clear", "stream_sid": self.stream_sid}))

    async def hangup(self) -> None:
        try:
            await self.ws.close()
        except RuntimeError:
            pass


def build_session(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics):
    clock = RealClock()
    transport = PhoneTransport(line, clock)
    session = JiyaSession(
        transport, repo, user_id=token_row.user_id, language=profile.language,
        call_name=profile.call_name, tts=tts_for(profile.language, "pcm16", rate),
        external_stt=False, stt_sample_rate=rate, prefetch_window=2, min_chunk_chars=150,
        clock=clock,
        timings=SessionTimings(call_max_s=CALL_MAX_SECONDS, wrapup_s=CALL_WRAPUP_SECONDS),
        barge_policy=BargeInPolicy(), on_opt_out=on_opt_out, metrics=metrics,
    )
    transport.bind(session)
    return session, transport


def _naive_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


@router.websocket("/ws/exotel/{token}")
async def ws_exotel(ws: WebSocket, token: str):
    global _live
    await ws.accept()
    repo = get_repo()
    token_row = redeem_call_token(repo, token)
    if token_row is None:
        await ws.close(code=4401)
        return
    profile = repo.get_profile(token_row.user_id)
    briefing = repo.get_briefing(token_row.briefing_id) if token_row.briefing_id else None
    if profile is None or briefing is None or briefing.user_id != token_row.user_id:
        if token_row.briefing_id:
            repo.update_attempts_for_briefing(
                token_row.user_id, token_row.briefing_id, status="failed", detail="no briefing"
            )
        await ws.close(code=4404)
        return

    session = None
    transport = None
    tasks: list[asyncio.Task] = []
    started = time.time()
    counted = False

    async def on_opt_out():
        repo.set_paused(token_row.user_id, True)

    try:
        while True:
            data = json.loads(await ws.receive_text())
            event = data.get("event")
            if event == "start" and session is None:
                info = data.get("start", {})
                rate = int(info.get("media_format", {}).get("sample_rate") or PHONE_SAMPLE_RATE)
                repo.update_attempts_for_briefing(
                    token_row.user_id, briefing.id, status="answered",
                    answered_at=_naive_utc(), provider_call_id=info.get("call_sid"),
                )
                if _live >= settings.MAX_PHONE_CALLS:
                    repo.update_attempts_for_briefing(token_row.user_id, briefing.id, status="failed", detail="capacity")
                    break
                _live += 1
                counted = True
                line = ExotelLine(ws, data.get("stream_sid") or info.get("stream_sid", ""), rate)
                metrics = CallMetrics(token_row.user_id)
                session, transport = build_session(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics)
                session.briefing = briefing
                tasks = [
                    asyncio.create_task(session._stt_loop()),
                    asyncio.create_task(session._run_briefing()),
                    asyncio.create_task(session._call_limit_watch()),
                    asyncio.create_task(session._idle_watch()),
                ]
                session._briefing_task = tasks[1]
            elif event == "media" and session is not None:
                await session.feed_audio(base64.b64decode(data["media"]["payload"]))
            elif event == "mark" and transport is not None:
                transport.on_mark(data.get("mark", {}).get("name", ""))
            elif event == "dtmf" and session is not None:
                await session.on_dtmf(str(data.get("dtmf", {}).get("digit", "")))
            elif event == "stop":
                break
            if session is not None and not session.running:
                break
    except (WebSocketDisconnect, RuntimeError):
        pass  # caller hung up, or we closed the socket ourselves (hang-up / hard cap)
    except Exception:
        logger.exception("Exotel call crashed (user=%s)", token_row.user_id)
    finally:
        if counted:
            _live -= 1
        duration = int(time.time() - started)
        if session is not None:
            await session.stop()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            finished = session.qa_mode or not session.running
            repo.update_attempts_for_briefing(
                token_row.user_id, briefing.id,
                status="completed" if finished else "answered", ended_at=_naive_utc(), duration_s=duration,
            )
            if session.metrics:
                emit_metrics(session.metrics, duration)
        try:
            await ws.close()
        except RuntimeError:
            pass
```
  Register in `daily_job.py` before the landing mount: `from newtalk.voice.exotel_call import router as exotel_router; app.include_router(exotel_router)`.
- [ ] **Step 5: Run → PASS** (`test_exotel_call.py`, `test_phone_repo.py`, then the whole suite). **Step 6: Commit** — `git add newtalk && git commit -m "feat(voice): Exotel media-stream endpoint driving the phone voice engine"`

---

### Task 4: Status webhook

**Files:** Create `newtalk/telephony/status.py`; modify `newtalk/scheduler/daily_job.py` (include router); Test `newtalk/tests/unit/test_exotel_status.py`.

**Interfaces:** `POST /telephony/exotel/status?k=<EXOTEL_STATUS_SECRET>` (JSON, or form-encoded). The attempt is found by `provider_call_id == CallSid` (fallback `CustomField` `a=<id>`). Mapping: `completed` with `ConversationDuration > 0` → `completed` (+ `duration_s`, `ended_at`); `completed` with no talk time, `busy`, `no-answer` → `missed` (only from `dialing`/`ready`/`answered`); `failed` → `failed`. Terminal states (`completed`, `failed`, `skipped`) are never downgraded. Unknown call → `200 {"ok": true, "matched": false}`. Wrong/missing key → `401`.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_exotel_status.py
import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import security
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.telephony import status

D = datetime.date(2026, 12, 8)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EXOTEL_STATUS_SECRET", "k3y")
    repo = NewTalkRepository(f"sqlite:///{tmp_path / 's.db'}")
    repo.create_tables()
    user, _ = repo.get_or_create_phone_user("+919876543210", datetime.datetime(2026, 12, 1))
    attempt = repo.claim_call_slot(user.id, D, "scheduled", None)
    repo.update_call_attempt(attempt.id, status="dialing", provider_call_id="CA9")
    app = FastAPI()
    app.include_router(status.router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    return TestClient(app), repo, user, attempt


def post(client, body, key="k3y"):
    return client.post(f"/telephony/exotel/status?k={key}", json=body)


def test_wrong_key_is_401(setup):
    client, *_ = setup
    assert post(client, {"CallSid": "CA9", "Status": "completed"}, key="nope").status_code == 401


@pytest.mark.parametrize("exotel, ours", [("no-answer", "missed"), ("busy", "missed"), ("failed", "failed")])
def test_unanswered_outcomes(setup, exotel, ours):
    client, repo, user, attempt = setup
    r = post(client, {"CallSid": "CA9", "Status": exotel, "ConversationDuration": 0})
    assert r.status_code == 200 and r.json()["matched"] is True
    assert repo.get_attempt(attempt.id).status == ours


def test_completed_sets_duration_and_late_events_do_not_downgrade(setup):
    client, repo, user, attempt = setup
    post(client, {"CallSid": "CA9", "Status": "completed", "ConversationDuration": 187})
    post(client, {"CallSid": "CA9", "Status": "no-answer"})
    row = repo.get_attempt(attempt.id)
    assert row.status == "completed" and row.duration_s == 187


def test_completed_with_zero_talk_time_counts_as_missed(setup):
    client, repo, user, attempt = setup
    post(client, {"CallSid": "CA9", "Status": "completed", "ConversationDuration": 0})
    assert repo.get_attempt(attempt.id).status == "missed"


def test_attempt_found_through_custom_field_when_sid_is_unknown(setup):
    client, repo, user, attempt = setup
    post(client, {"CallSid": "CA-other", "Status": "no-answer", "CustomField": f"a={attempt.id}"})
    assert repo.get_attempt(attempt.id).status == "missed"


def test_unknown_call_is_acknowledged(setup):
    client, *_ = setup
    r = post(client, {"CallSid": "CA-unknown", "Status": "completed"})
    assert r.status_code == 200 and r.json()["matched"] is False
```
- [ ] **Step 2: Run → FAIL. Step 3: Implement**

```python
# newtalk/telephony/status.py
from __future__ import annotations

import datetime
import hmac
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from newtalk.api.security import get_repo
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

router = APIRouter()
_TERMINAL = {"completed", "failed", "skipped"}


@router.post("/telephony/exotel/status")
async def exotel_status(request: Request, k: str = "", repo: NewTalkRepository = Depends(get_repo)):
    secret = settings.EXOTEL_STATUS_SECRET or ""
    if not secret or not hmac.compare_digest(k, secret):
        raise HTTPException(status_code=401, detail="invalid key")
    try:
        data = await request.json()
    except ValueError:
        data = dict((await request.form()).items())
    sid = str(data.get("CallSid") or "")
    attempt = repo.get_attempt_by_provider_id(sid) if sid else None
    if attempt is None:
        match = re.match(r"a=(\d+)$", str(data.get("CustomField") or ""))
        attempt = repo.get_attempt(int(match.group(1))) if match else None
    if attempt is None:
        return {"ok": True, "matched": False}

    outcome = str(data.get("Status") or "").lower()
    try:
        talk = int(float(data.get("ConversationDuration") or 0))
    except ValueError:
        talk = 0
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    if attempt.status == "completed" and attempt.duration_s is None and outcome == "completed" and talk > 0:
        repo.update_call_attempt(attempt.id, duration_s=talk, ended_at=now)  # the stream finished first
    elif attempt.status in _TERMINAL:
        pass
    elif outcome == "completed" and talk > 0:
        repo.update_call_attempt(attempt.id, status="completed", duration_s=talk, ended_at=now)
    elif outcome in ("completed", "busy", "no-answer"):
        if attempt.status in ("dialing", "ready", "answered"):
            repo.update_call_attempt(attempt.id, status="missed", ended_at=now)
    elif outcome == "failed":
        repo.update_call_attempt(attempt.id, status="failed", detail="exotel failed", ended_at=now)
    return {"ok": True, "matched": True}
```
  Register the router in `daily_job.py`.
- [ ] **Step 4: Run → PASS.** **Step 5: Commit** — `git add newtalk/telephony/status.py newtalk/tests/unit/test_exotel_status.py newtalk/scheduler/daily_job.py && git commit -m "feat(telephony): Exotel status webhook"`

---

### Task 5: Scheduler rewrite — assemble, dial, retry once, SMS fallback

**Files:** Rewrite `newtalk/scheduler/ring.py`; extend `newtalk/auth/sms.py` (`send_notice`); update `newtalk/scheduler/daily_job.py`; change `repo.claim_test_slot` to use `product.TEST_CALLS_PER_DAY` instead of the hard-coded 3; **replace** `newtalk/tests/unit/test_ring.py`, `test_integration_two_users.py` and the Telegram-based tests in `test_dashboard_routes.py` with Telegram-free equivalents; Test: `newtalk/tests/unit/test_dialer.py`.

**Interfaces:**
- Consumes: `can_dial`, `TelephonyProvider`/`TelephonyError`, `issue_call_token`, `assemble_user_briefing`, repository slot methods, `SmsProvider.send_notice`.
- Produces: `tick(repo, now=None, telephony=None, sms=None, assemble=assemble_user_briefing, max_assemble=10, calls_enabled=None) -> dict` with stats keys `assembled, dialed, missed, retried, sms, failed, skipped, deferred`; `start_test_call(user_id, repo, telephony, assemble=assemble_user_briefing, now=None) -> dict` (`{"status": "dialing", "attempt_id": n}` or `{"error": "..."}`); constants `PRE_ASSEMBLE=10 min`, `LATE_GRACE=15 min`, `DIAL_TIMEOUT=3 min`, `RETRY_AFTER=10 min`, `MAX_ASSEMBLE_PER_TICK=10`.
- `SmsProvider.send_notice(phone_e164: str, key: str, variables: dict) -> None` with `key ∈ {"missed_call", "trial_ended"}`. `ConsoleSmsProvider.notices: list[tuple[str, str, dict]]`. `Msg91Provider.send_notice` posts to MSG91's Flow API (`https://control.msg91.com/api/v5/flow`) with `{"template_id": <per-key setting>, "recipients": [{"mobiles": "91…", **variables}]}` and the `authkey` header; settings `MSG91_TEMPLATE_MISSED`, `MSG91_TEMPLATE_TRIAL_ENDED`. Confirm the Flow API shape in MSG91's current docs and adjust test + code together; errors → `SmsError` without leaking the key.
- State per local day (`call_attempts.slot`/`status`): `scheduled`: *(none)* → `ready` (T−10…T) → `dialing` → `answered` → `completed` | `missed` | `failed` | `skipped`; `retry`: same states, created only when `scheduled` is `missed` for ≥ `RETRY_AFTER`; `sms`: a unique slot claimed once after `retry` is `missed`.

- [ ] **Step 1: Write the failing tests**

```python
# newtalk/tests/unit/test_dialer.py
import datetime
from zoneinfo import ZoneInfo

import pytest

from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import ring
from newtalk.telephony.provider import FakeTelephony, TelephonyError

IST = ZoneInfo("Asia/Kolkata")
UTC = datetime.timezone.utc
DAY = datetime.date(2026, 12, 8)


def at(hour, minute, day=DAY):
    return datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST).astimezone(UTC)


def fake_assemble(user_id, repo):
    b = repo.create_briefing("script", 120, story_count=3, user_id=user_id)
    return {"briefing_id": b.id, "story_count": 3}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "MAX_DAILY_CALL_MINUTES", 10_000)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'd.db'}")
    r.create_tables()
    return r


def make_user(repo, phone="+919876543210", call_time="07:30", consent=True, verified=True, trial=True):
    user, _ = repo.get_or_create_phone_user(phone, datetime.datetime(2026, 12, 1))
    if not verified:
        with repo.session_scope() as s:
            s.get(type(user), user.id).phone_verified_at = None
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language="en",
                        call_time=call_time, timezone="Asia/Kolkata")
    if consent:
        repo.set_consent(user.id, True)
    if trial:
        repo.start_trial(user.id, datetime.datetime(2026, 12, 7), 5, f"h-{phone}")
    return user


def run(repo, now, tel, sms=None, **kw):
    return ring.tick(repo, now=now, telephony=tel, sms=sms or ConsoleSmsProvider(), assemble=fake_assemble, **kw)


def test_assembles_ten_minutes_early_and_dials_exactly_once_at_the_time(repo):
    user, tel = make_user(repo), FakeTelephony()
    s = run(repo, at(7, 20), tel)
    assert s["assembled"] == 1 and tel.calls == []
    s = run(repo, at(7, 30), tel)
    assert s["dialed"] == 1 and len(tel.calls) == 1 and tel.calls[0]["to"] == "+919876543210"
    for minute in (31, 32, 33):  # duplicate ticks / restarts
        run(repo, at(7, minute), tel)
    assert len(tel.calls) == 1
    attempt = repo.get_call_attempt(user.id, DAY, "scheduled")
    assert attempt.status == "dialing" and attempt.provider_call_id == "CA-fake-1"


def test_never_dials_unsafe_users(repo):
    tel = FakeTelephony()
    make_user(repo, "+919876500001", verified=False)
    make_user(repo, "+919876500002", consent=False)
    make_user(repo, "+919876500003", trial=False)
    paused = make_user(repo, "+919876500004")
    repo.set_paused(paused.id, True)
    for minute in (20, 25, 30, 31):
        run(repo, at(7, minute), tel)
    assert tel.calls == []


def test_outside_call_window_is_skipped(repo):
    user, tel = make_user(repo, call_time="06:00"), FakeTelephony()
    run(repo, at(5, 50), tel)
    run(repo, at(6, 0), tel)
    assert tel.calls == []
    assert repo.get_call_attempt(user.id, DAY, "scheduled").status == "skipped"


def test_kill_switch_stops_dialing_but_not_the_app(repo):
    make_user(repo)
    tel = FakeTelephony()
    run(repo, at(7, 20), tel, calls_enabled=False)
    run(repo, at(7, 30), tel, calls_enabled=False)
    assert tel.calls == []


def test_retryable_error_is_retried_on_the_next_tick_nonretryable_is_final(repo):
    user, tel = make_user(repo), FakeTelephony()
    run(repo, at(7, 20), tel)
    tel.fail_next = TelephonyError("down", retryable=True)
    run(repo, at(7, 30), tel)
    assert tel.calls == [] and repo.get_call_attempt(user.id, DAY, "scheduled").status == "ready"
    run(repo, at(7, 31), tel)
    assert len(tel.calls) == 1

    other = make_user(repo, "+919876511111", call_time="07:40")
    run(repo, at(7, 30), tel)
    tel.fail_next = TelephonyError("bad number", retryable=False)
    run(repo, at(7, 40), tel)
    run(repo, at(7, 41), tel)
    assert repo.get_call_attempt(other.id, DAY, "scheduled").status == "failed"
    assert [c["to"] for c in tel.calls if c["to"] == "+919876511111"] == []  # never retried


def test_unanswered_call_retries_once_then_sends_one_sms(repo):
    user, tel, sms = make_user(repo), FakeTelephony(), ConsoleSmsProvider()
    run(repo, at(7, 20), tel, sms)
    run(repo, at(7, 30), tel, sms)
    attempt = repo.get_call_attempt(user.id, DAY, "scheduled")
    repo.update_call_attempt(attempt.id, status="missed", ended_at=at(7, 31).replace(tzinfo=None))
    run(repo, at(7, 35), tel, sms)
    assert len(tel.calls) == 1, "retry waits the full 10 minutes"
    s = run(repo, at(7, 42), tel, sms)
    assert s["retried"] == 1 and len(tel.calls) == 2
    retry = repo.get_call_attempt(user.id, DAY, "retry")
    repo.update_call_attempt(retry.id, status="missed")
    s = run(repo, at(7, 55), tel, sms)
    assert s["sms"] == 1 and [n[1] for n in sms.notices] == ["missed_call"]
    for minute in (56, 57, 58):
        run(repo, at(7, minute), tel, sms)
    assert len(tel.calls) == 2 and len(sms.notices) == 1


def test_no_callback_for_three_minutes_counts_as_missed(repo):
    user, tel = make_user(repo), FakeTelephony()
    run(repo, at(7, 20), tel)
    run(repo, at(7, 30), tel)
    run(repo, at(7, 34), tel)
    assert repo.get_call_attempt(user.id, DAY, "scheduled").status == "missed"


def test_test_call_dials_and_is_capped_per_day(repo):
    user, tel = make_user(repo), FakeTelephony()
    now = at(7, 5)
    first = ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    assert first["status"] == "dialing" and len(tel.calls) == 1
    ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    third = ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    assert "error" in third and len(tel.calls) == 2


def test_test_call_respects_can_dial(repo):
    user, tel = make_user(repo, verified=False), FakeTelephony()
    result = ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=at(7, 5))
    assert "error" in result and tel.calls == []
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement.** SMS: add `ConsoleSmsProvider.notices` + `send_notice` (log masked) and `Msg91Provider.send_notice` as specified. Rewrite `ring.py` — delete every Telegram import/string, keep the public names `tick` and `start_test_call`:

```python
# newtalk/scheduler/ring.py
from __future__ import annotations

import datetime
import logging
from typing import Callable
from zoneinfo import ZoneInfo

from newtalk.api.security import issue_call_token
from newtalk.composer.user_briefing import assemble_user_briefing
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.telephony.dial_policy import can_dial
from newtalk.telephony.provider import TelephonyError

logger = logging.getLogger(__name__)
PRE_ASSEMBLE = datetime.timedelta(minutes=10)
LATE_GRACE = datetime.timedelta(minutes=15)
DIAL_TIMEOUT = datetime.timedelta(minutes=3)
RETRY_AFTER = datetime.timedelta(minutes=10)
MAX_ASSEMBLE_PER_TICK = 10

TEST_CALL_ERRORS = {
    "no_phone": "Verify your number first.",
    "unverified": "Verify your number first.",
    "no_consent": "Please accept the calling consent first.",
    "paused": "Calls are paused. Resume them first.",
    "not_entitled": "Your free trial has ended.",
    "outside_window": "We only call between 7 am and 9 pm.",
    "kill_switch": "Calls are temporarily switched off. Please try later.",
    "no_profile": "Save your profile first.",
}


def _naive_utc(moment: datetime.datetime) -> datetime.datetime:
    return moment.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _dial(repo, telephony, user, attempt, now) -> str:
    """'dialed' | 'retry_later' | 'failed'. The ONLY place place_call is invoked."""
    try:
        token = issue_call_token(repo, user.id, attempt.briefing_id)
        call_id = telephony.place_call(to_e164=user.phone_e164, token=token, attempt_id=attempt.id)
    except TelephonyError as exc:
        if exc.retryable:
            return "retry_later"
        repo.update_call_attempt(attempt.id, status="failed", detail=str(exc)[:200])
        return "failed"
    repo.update_call_attempt(attempt.id, status="dialing", rung_at=_naive_utc(now), provider_call_id=call_id)
    return "dialed"
```
  `tick` — one loop over `repo.list_active_profiles()`; per profile compute `local_now`, `call_dt`, `delta = local_now - call_dt`, `local_date`, `enabled = settings.CALLS_ENABLED if calls_enabled is None else calls_enabled`; skip profiles without `call_time` or with an unparsable time/zone (as today). Steps, in order:
  1. **Assemble:** `scheduled = repo.get_call_attempt(uid, local_date, "scheduled")`; if `None` and `-PRE_ASSEMBLE <= delta <= LATE_GRACE` and `can_dial(user, profile, now, calls_enabled=enabled, check_window=False).ok`: respect `max_assemble` (`deferred`), `claim_call_slot` (if `None` continue), run `assemble(uid, repo)` (exception → `failed`, `stats["failed"]`, continue), set `status="ready", briefing_id=…`, `assembled += 1`, reload `scheduled`.
  2. **Dial** for `slot in ("scheduled", "retry")` when that attempt is `ready` and `delta >= 0` (for `retry` use `now - attempt.created_at` for the lateness check): too late (`> LATE_GRACE`) → `failed "too late"`; else `decision = can_dial(user, profile, now, calls_enabled=enabled)`; if not ok: `kill_switch` leaves the attempt `ready` (resumes later), any other reason → `skipped` with `detail=decision.reason` (`skipped += 1`); also stop dialing when the daily-minutes budget is spent (Task 8 adds `repo.daily_call_minutes`; until then skip this check); else `_dial(...)` → `dialed += 1` (and `retried += 1` for the retry slot); `retry_later` → leave `ready`.
  3. **Timeout:** an attempt in `dialing` with `now - rung_at >= DIAL_TIMEOUT` → `missed` (`missed += 1`).
  4. **Retry:** `scheduled` is `missed` and `now - (ended_at or rung_at) >= RETRY_AFTER` and no `retry` attempt yet and `can_dial(...)` ok → `claim_call_slot(uid, local_date, "retry", scheduled.briefing_id)`, set it `ready`, run step 2 for it in the same tick.
  5. **SMS:** `retry` is `missed` and no `sms` slot yet → `claim_call_slot(uid, local_date, "sms")`; if claimed and `sms` is not `None` → `sms.send_notice(user.phone_e164, "missed_call", {"name": profile.call_name})`, set the slot `completed`, `sms += 1`; on exception log, set the slot `failed`, never retry.
  `start_test_call(user_id, repo, telephony, assemble=assemble_user_briefing, now=None)`: load user/profile; `can_dial(..., check_window=True)`; on failure return `{"error": TEST_CALL_ERRORS[reason]}`; `repo.claim_test_slot(user_id, local_date)` (`None` → `{"error": "You've used today's test calls. Try again tomorrow."}`); assemble (exception → `failed` + friendly error); `ready` → `_dial`; `dialed` → `{"status": "dialing", "attempt_id": attempt.id}`, otherwise `{"error": "We couldn't place the call right now. Please try again in a minute."}`.
  `daily_job._run_ring_tick`: build `telephony = get_telephony()` and `sms = get_sms_provider()` once at startup (log one warning when telephony is `None`) and call `tick(get_repo(), telephony=telephony, sms=sms)`; delete the Telegram poller start. With `telephony is None`, `tick` must still assemble and then leave attempts `ready` (no dialing) so dev environments behave.
- [ ] **Step 4: Run `.venv/bin/python -m pytest newtalk/tests/unit -q` → PASS.** **Step 5: Commit** — `git add -A newtalk && git commit -m "feat(scheduler): dial users by phone with one retry and SMS fallback"`

---

### Task 6: "Call me now", paused banner, trial-ended SMS

**Files:** Modify `newtalk/api/routes.py`, `newtalk/web/app.js`, `newtalk/scheduler/ring.py`, `newtalk/db/repository.py`; Tests: `newtalk/tests/unit/test_phone_routes.py`, `test_trial_notice.py`.

**Interfaces:**
- `POST /api/me/call` → `start_test_call(user.id, repo, telephony=Depends(get_telephony_dep))`; success `200 {"status": "dialing"}`; errors: daily-cap message → `429`, any other → `409`. With no telephony provider: `503 "Phone calls are not enabled"` unless `settings.ALLOW_BROWSER_CALL` (dev) in which case keep returning the old browser `call_path` flow. `get_telephony_dep()` is overridable in tests.
- Repository: `list_trial_ended_unnotified(now) -> list[User]` (`trial_ends_at <= now`, `trial_end_notified_at IS NULL`, `plan == "trial"`, phone verified), `mark_trial_end_notified(user_id, now)`.
- `notify_trial_ended(repo, sms, now)` in `ring.py`, called once per `tick`: sends `sms.send_notice(phone, "trial_ended", {"name": …})` exactly once per user, then marks the user.

- [ ] **Step 1: Failing tests** — (a) `POST /api/me/call` with `FakeTelephony` returns `{"status": "dialing"}` and records one call; an unverified or expired user gets `409` with the friendly text; the third call in a day gets `429`; with no provider and `ALLOW_BROWSER_CALL` off → `503`. (b) `notify_trial_ended` sends one notice per expired-trial user across repeated ticks, none for active trials, none for `owner`/`paid` plans, none for unverified phones.
- [ ] **Step 2: Run → FAIL. Step 3: Implement.** In `app.js`: the "Call me now" handler shows "Your phone will ring in a few seconds — pick up!" and disables the button for 60 s; map `409/429/503` messages into the card; when `me.paused` show "Calls are paused. [Resume]" (uses the existing `POST /api/me/pause {paused:false}`); remove the browser-call navigation except behind a dev-only `?devcall=1` flag.
- [ ] **Step 4: Run → PASS.** **Step 5: Commit** — `git add -A && git commit -m "feat: call-me-now dials the phone; trial-ended SMS; resume banner"`

---

### Task 7: Remove Telegram

**Files:** Delete `newtalk/notify/telegram.py` (and the `notify/` package if nothing else uses it) and any Telegram tests; modify `settings.py`, `daily_job.py`, `newtalk/.env.example`, `CLAUDE.md`, `DEPLOY.md`, `OVERVIEW.md`, `newtalk/web/*`.

- [ ] **Step 1:** `grep -rni "telegram" newtalk docs CLAUDE.md DEPLOY.md OVERVIEW.md newtalk/.env.example | grep -v "docs/superpowers"` → list every hit.
- [ ] **Step 2:** Remove the module, `_start_telegram_poller`, `_stop_telegram`, `TELEGRAM_*` settings and env docs, and the Telegram strings in `app.js`/`call.js`. `NotificationChannel.telegram_*` columns stay in the schema (no destructive migration) but are no longer read or written.
- [ ] **Step 3:** Re-run the grep → only `docs/superpowers` history and the unused schema columns remain. Run the whole suite → PASS.
- [ ] **Step 4: Commit** — `git add -A && git commit -m "chore: remove Telegram delivery"`

---

### Task 8: Cost guard, readiness endpoint, log hygiene

**Files:** Create `newtalk/observability.py`; modify `newtalk/scheduler/daily_job.py`, `newtalk/scheduler/ring.py`, `newtalk/db/repository.py`, `newtalk/api/routes.py`; Tests: `test_observability.py`, `test_cost_guard.py`.

**Interfaces:**
- `PhoneMaskFilter(logging.Filter)`: rewrites any `+91` + 10 digits in the formatted message to `+91 ••••• ••XYZ` (last three digits) and clears `record.args`; `configure_logging(json: bool)` installs it on the root handlers (and a one-line JSON formatter `{"ts","level","logger","msg"}` when `json=True`).
- Repository: `daily_call_minutes(local_day) -> float` = sum of `call_attempts.duration_s` for that `local_date` ÷ 60. In `tick`'s dial step, when `daily_call_minutes(local_date) >= settings.MAX_DAILY_CALL_MINUTES` do not dial (`deferred += 1`) and log one WARNING per day.
- `GET /healthz` (no auth): `{"status": "ok"|"degraded", "db": bool, "scheduler": bool, "last_pipeline_age_min": int|null, "telephony": "exotel"|"none", "calls_enabled": bool}`; HTTP 503 and `degraded` if the DB ping fails or the scheduler is not running. `GET /api/admin/calls/summary` (admin key): today's attempts by status, minutes used, p50/p95 of `first_audio_s` and `barge_in_ms` from `logs/call_metrics.jsonl`.

- [ ] **Step 1: Failing tests**

```python
# newtalk/tests/unit/test_observability.py
import logging

from newtalk.observability import PhoneMaskFilter


def test_phone_numbers_are_masked_in_messages_and_args():
    f = PhoneMaskFilter()
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "dialing %s now (+919876543210)", ("+919123456789",), None)
    assert f.filter(rec)
    text = rec.getMessage()
    assert "9876543210" not in text and "9123456789" not in text
    assert "••210" in text and "••789" in text
```
```python
# newtalk/tests/unit/test_cost_guard.py  (import make_user, run, at, DAY, FakeTelephony from test_dialer)
def test_daily_minute_budget_stops_new_dials(repo, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DAILY_CALL_MINUTES", 5)
    first = make_user(repo, "+919876500001")
    tel = FakeTelephony()
    run(repo, at(7, 20), tel)
    run(repo, at(7, 30), tel)
    attempt = repo.get_call_attempt(first.id, DAY, "scheduled")
    repo.update_call_attempt(attempt.id, status="completed", duration_s=6 * 60)
    make_user(repo, "+919876500002", call_time="07:40")
    run(repo, at(7, 30), tel)
    run(repo, at(7, 40), tel)
    assert len(tel.calls) == 1
```
  (Add `from newtalk.config import settings` and `from newtalk.tests.unit.test_dialer import ...` imports; keep the autouse `_cfg` fixture by importing it too, or restate it.)
- [ ] **Step 2: Run → FAIL. Step 3: Implement** the filter (`re.compile(r"\+91\d{10}")`), JSON formatter, `daily_call_minutes`, the guard, `/healthz`, the admin summary; call `configure_logging(json=os.getenv("LOG_JSON", "0") == "1")` at the top of `daily_job.main()`.
- [ ] **Step 4: Run → PASS.** **Step 5: Commit** — `git add -A && git commit -m "feat(ops): phone-masked logs, cost guard, readiness and admin call summary"`

---

### Task 9: Deployment, CI, runbook and launch checklist

**Files:** Create `Dockerfile`, `docker-compose.yml`, `deploy/Caddyfile`, `.github/workflows/ci.yml`, `requirements-prod.txt`, `docs/RUNBOOK.md`, `docs/LAUNCH_CHECKLIST.md`, `scripts/call_report.py`, `newtalk/tests/unit/test_call_report.py`; modify `DEPLOY.md`, `CLAUDE.md`, `newtalk/.env.example`.

- [ ] **Step 1: Prod requirements.** `grep -rn "import sounddevice\|import twilio\|from twilio" newtalk` and note the users (dev client, legacy phone path). Create `requirements-prod.txt` = `requirements.txt` minus `sounddevice` and `twilio`, plus `miniaudio`, pinned to the versions installed (`.venv/bin/pip freeze`). Delete the legacy Twilio phone path (`voice/phone_call.py`, `/call/phone`, the Twilio handlers in `voice/call_app.py`) **only if** nothing else imports them; otherwise keep it and note it in the runbook.
- [ ] **Step 2: `Dockerfile`**

```dockerfile
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/data/hf
WORKDIR /app
COPY requirements-prod.txt .
RUN pip install -r requirements-prod.txt
COPY newtalk ./newtalk
COPY scripts ./scripts
RUN useradd -m app && mkdir -p /data /app/logs && chown -R app /data /app/logs
USER app
ENV DATABASE_URL=sqlite:////data/newtalk.db
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"
CMD ["python", "-m", "newtalk.scheduler.daily_job"]
```
- [ ] **Step 3: `docker-compose.yml` and `deploy/Caddyfile`**

```yaml
services:
  app:
    build: .
    env_file: newtalk/.env
    environment: { APP_ENV: production, LOG_JSON: "1" }
    volumes: ["newzring-data:/data", "newzring-logs:/app/logs"]
    restart: unless-stopped
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    environment: { DOMAIN: "${DOMAIN}" }
    volumes: ["./deploy/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy-data:/data"]
    depends_on: [app]
    restart: unless-stopped
volumes: { newzring-data: {}, newzring-logs: {}, caddy-data: {} }
```
```
{$DOMAIN} {
    encode zstd gzip
    reverse_proxy app:8000
}
```
  (WebSockets pass through `reverse_proxy` automatically.)
- [ ] **Step 4: CI** — `.github/workflows/ci.yml`: on push/PR → `actions/checkout@v4`, `actions/setup-python@v5` (3.12), `pip install torch --index-url https://download.pytorch.org/whl/cpu`, `pip install -r requirements-prod.txt pytest`, `pytest newtalk/tests/unit -q`.
- [ ] **Step 5: `scripts/call_report.py`** reading `logs/call_metrics.jsonl` (path argument optional): prints call count, p50/p95 of `first_audio_s`, each value in `barge_in_ms` and `answer_latency_ms`, mean `duration_s`, and the share per `ended_reason`. Test:

```python
# newtalk/tests/unit/test_call_report.py
import json
import subprocess
import sys


def test_report_prints_percentiles(tmp_path):
    path = tmp_path / "m.jsonl"
    rows = [{"user_id": i, "duration_s": 200 + i, "first_audio_s": 1.0 + i / 10, "barge_in_ms": [300 + i],
             "answer_latency_ms": [1200], "backchannels": 1, "commands": 0, "ended_reason": "wrapup"} for i in range(10)]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    out = subprocess.run([sys.executable, "scripts/call_report.py", str(path)], capture_output=True, text=True, check=True).stdout
    assert "calls: 10" in out and "first_audio_s p50" in out and "wrapup" in out
```
- [ ] **Step 6: `docs/RUNBOOK.md`** — each item as *symptom → check → fix*: (1) no calls going out (`/healthz`, `CALLS_ENABLED`, logs, Exotel credits/KYC/IP allow-list); (2) call rings but silence (is `wss://` reachable, `PUBLIC_BASE_URL` https, Caddy WS, token 10-minute expiry, Deepgram/TTS keys); (3) choppy audio (`PHONE_LEAD_SECONDS`, CPU, latency to Exotel, 16 vs 8 kHz); (4) Jiya talks over the user (`vad_hold_s`, echo, speakerphone); (5) cuts off on "hmm" (policy fillers list); (6) OTP SMS not arriving (MSG91 DLT template status, balance, rate limits); (7) LLM key dead (`GROQ_API_KEY` → fallback behaviour, rotate keys); (8) Exotel outage (kill switch + banner); (9) DB backup/restore (`scripts/backup_db.sh`, nightly cron, restore drill); (10) deleting a user's data on request (`DELETE /api/me` or admin SQL via repository); (11) rotating `SESSION_SECRET` (invalidates sessions and tokens; **never rotate `PHONE_HASH_PEPPER`**); (12) legacy Twilio path status.
- [ ] **Step 7: `docs/LAUNCH_CHECKLIST.md`** — copy this and tick it in the launch PR:
  1. Owner prerequisites done (spec §7); legal pages reviewed by counsel; landing placeholders replaced (domain, email, `draft` banners).
  2. Staging: `docker compose up -d` on the VPS, `/healthz` ok, HTTPS valid, Exotel can open the `wss://` URL (Task 0 tool).
  3. **Real-call acceptance** on the owner's phone, English + Hinglish, mobile data, speaker and earphones: pickup → first audio ≤ 2 s; "hmm" never interrupts; "ruko"/"next"/"dobara" work; a question is answered in ≤ 2 sentences; barge-in stops speech ≤ 400 ms after the first real word (p95 from `call_report.py`); press 9 pauses the account; the call ends by 5:00; missed call → retry after 10 min → exactly one SMS.
  4. **Five-phone concurrency test** (team phones, same minute): all ring, no cross-talk, p95 metrics within targets, CPU < 70 %.
  5. **Soak:** one scheduled call per day for 3 days on the owner's number; memory flat, no leaked tasks, logs contain no unmasked numbers, backup restore drill done.
  6. Cost check: telephony price × minutes + LLM + SMS per trial user ≤ ₹40; `MAX_DAILY_CALL_MINUTES` set to an affordable number.
  7. Rollback plan: `CALLS_ENABLED=0` (instant), previous image tag, DB backup path.
  8. Soft launch to ≤ 20 invited users for one week before any marketing; review `call_report.py` daily.
- [ ] **Step 8: Update docs** — `DEPLOY.md` to the Docker/Caddy flow (domain, `.env` from `.env.example`, `docker compose up -d`, Exotel setup: allow-list our IP, no applet needed because the Connect API is used); `CLAUDE.md` (new flow, env vars, commands, "`can_dial` is the only gate to a ringing phone", link to the spec); `newtalk/.env.example` (all new variables with comments; drop Telegram/Twilio-only ones).
- [ ] **Step 9: Run** `.venv/bin/python -m pytest newtalk/tests/unit -q` and, if Docker is available, `docker build .` → both succeed. **Commit** — `git add -A && git commit -m "ops: docker deployment, CI, runbook and launch checklist"`

---

## Definition of done
- [ ] Unit suite green; no test dials a real number; `grep -rni telegram newtalk` finds nothing outside the unused schema columns.
- [ ] Task 0 notes exist and every "Verified fact" is confirmed or corrected in the code and this plan.
- [ ] With real Exotel credentials on the owner's phone: a scheduled call and a "Call me now" call both connect, Jiya speaks within 2 s, barge-in and fillers behave as in Part 3, press 9 pauses the account, the call never exceeds 5:00.
- [ ] The status webhook updates attempts; a missed call retries once and sends exactly one SMS.
- [ ] `/healthz` is ok in the container; logs show masked numbers only; `CALLS_ENABLED=0` stops dialing within one tick.
- [ ] `docs/LAUNCH_CHECKLIST.md` items 1–5 are ticked with evidence (metrics output pasted into the PR).

## After launch (not in scope here)
Payments and paid plans; Postgres + Alembic; more languages and markets (another CPaaS behind `TelephonyProvider`); resume mid-chunk at sentence granularity; WhatsApp reminders; family/gift sign-ups; A/B tests on landing copy; evaluate a native-quality Hindi voice (e.g. Sarvam/Azure) to replace edge-tts.
