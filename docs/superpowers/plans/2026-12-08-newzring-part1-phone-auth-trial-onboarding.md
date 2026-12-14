# NewzRing Part 1 — Phone OTP Auth, Trial, Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Session kickoff prompt (paste this into a fresh session)

> Read `docs/superpowers/specs/2026-12-08-newzring-production-design.md` and then
> `docs/superpowers/plans/2026-12-08-newzring-part1-phone-auth-trial-onboarding.md`. Execute the plan task by task
> with TDD (superpowers:test-driven-development), commit after each task, and stop at the "Definition of done" checklist.
> Never touch the real `newtalk.db`; all tests use `sqlite:///:memory:` or `tmp_path`. Never print API keys or OTPs outside dev logs.

**Goal:** Replace invite-code sign-in with mobile-number SMS-OTP login, add a 5-day free-trial/entitlement model, and
rebuild the dashboard into login → OTP → onboarding → home — with Telegram removed from the user-facing flow.

**Architecture:** New `newtalk/auth/` (phone normalisation, OTP service, SMS providers) and `newtalk/accounts/`
(trial/entitlement) packages; `users` gets phone + trial columns via migration v4; `routes.py` gets two OTP endpoints and an
extended `/api/me`; `ring.tick` skips non-entitled users; the SPA in `newtalk/web/` is rewritten around a small screen state
machine. Everything stays in the single FastAPI process and repository layer.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 (SQLite), httpx (MSG91 client; tests use `httpx.MockTransport`), pytest, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-08-newzring-production-design.md` (sections 1, 3, 5).

## Global Constraints
- Phone numbers: Indian mobiles only, stored as E.164 `+91XXXXXXXXXX` (first digit 6–9); never logged unmasked outside the dev console SMS provider.
- OTP: 6 digits, valid 5 min, max 5 verify attempts, 30 s resend cooldown, ≤3 sends/phone/hour, ≤10 sends/IP/hour; stored only as HMAC hash.
- Trial: `TRIAL_DAYS = 5`, starts when consent is first granted, one per phone number (salted-hash ledger survives account deletion).
- Hand-invited testers (`auth_provider="invite"`) and the owner (id 1) get `plan="owner"` = never trial-limited, so existing tests/demos keep working.
- `ALLOW_INVITE_LOGIN` defaults to `1` (dev); production `.env` sets `0`.
- No third-party JS/CSS/fonts in the dashboard; CSP in `daily_job.py` (`script-src 'self'`) must keep working.
- Timestamps are naive UTC (`datetime.datetime.utcnow()`), as everywhere in the repo.
- Python style: follow existing files (type hints, `from __future__ import annotations`, no new comments unless the WHY is non-obvious).

## Review Focus
- `+91 98765-43210`, `09876543210`, `0091…`, `919876543210`, whitespace, letters, 9/11-digit input, and numbers starting 0–5 → normalised or rejected with a friendly message, never a 500.
- Concurrent first verify for the same new number (double tap) → exactly one user row (unique index + retry).
- Wrong code ×5 then the right code → still rejected (`too_many_attempts`); expired code → `expired`; a new request invalidates the old challenge.
- Deleting an account then signing up again with the same number → **no second trial**.
- A user with trial `expired` who signs in still reaches the dashboard (read-only banner), but `ring.tick` never rings them.
- SMS provider outage → clear 502-style message, no stack trace, and the failed send still counts toward rate limits.

## File Structure
| File | Responsibility |
|---|---|
| `newtalk/config/product.py` (new) | Product constants (trial days, call limits, windows) shared by all parts |
| `newtalk/auth/__init__.py`, `phone.py` (new) | `normalize_in_phone`, `mask_phone`, `phone_hash` |
| `newtalk/auth/sms.py` (new) | `SmsProvider` protocol, `ConsoleSmsProvider`, `Msg91Provider`, `get_sms_provider` |
| `newtalk/auth/otp.py` (new) | `request_otp`, `verify_otp`, `OtpError` (pure service over the repository) |
| `newtalk/accounts/__init__.py`, `entitlement.py` (new) | `TrialState`, `trial_state`, `is_entitled` |
| `newtalk/db/models.py` | `User` phone/trial columns, `OtpChallenge`, `TrialLedger` |
| `newtalk/db/migrations.py` | Migration v4 (columns + unique index + owner plan) |
| `newtalk/db/repository.py` | Phone-user, OTP, trial methods |
| `newtalk/api/routes.py` | `/api/auth/otp/request`, `/api/auth/otp/verify`, `_me_view`, consent→trial |
| `newtalk/scheduler/ring.py` | Skip non-entitled users |
| `newtalk/config/settings.py` | `SMS_PROVIDER`, `MSG91_*`, `PHONE_HASH_PEPPER`, `ALLOW_INVITE_LOGIN`, `APP_ENV` |
| `newtalk/web/index.html`, `app.js`, `style.css` | New SPA screens |
| `newtalk/tests/unit/test_phone.py`, `test_sms.py`, `test_otp.py`, `test_entitlement.py`, `test_auth_routes.py` (new) | Tests |

---

### Task 1: Product constants and phone normalisation

**Files:**
- Create: `newtalk/config/product.py`, `newtalk/auth/__init__.py`, `newtalk/auth/phone.py`
- Modify: `newtalk/config/settings.py`
- Test: `newtalk/tests/unit/test_phone.py`

**Interfaces:**
- Produces: `product.TRIAL_DAYS: int`, `product.CALL_MAX_SECONDS`, `CALL_WRAPUP_SECONDS`, `CALL_WINDOW_START`, `CALL_WINDOW_END`, `TEST_CALLS_PER_DAY`;
  `normalize_in_phone(raw: str) -> str` (raises `ValueError` with a user-safe message); `mask_phone(e164: str) -> str`;
  `phone_hash(e164: str) -> str` (HMAC-SHA256 hex, keyed by `settings.PHONE_HASH_PEPPER or settings.SESSION_SECRET`, `RuntimeError` if neither).

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_phone.py
import pytest

from newtalk.auth.phone import mask_phone, normalize_in_phone, phone_hash
from newtalk.config import settings


@pytest.mark.parametrize(
    "raw",
    ["9876543210", "+91 98765 43210", "+91-98765-43210", "09876543210", "0091 9876543210",
     "919876543210", " 98765 43210 "],
)
def test_normalizes_valid_indian_mobiles(raw):
    assert normalize_in_phone(raw) == "+919876543210"


@pytest.mark.parametrize(
    "raw", ["", "abc", "12345", "98765432", "98765432101", "5876543210", "+14155552671", "+91 1234567890"]
)
def test_rejects_invalid(raw):
    with pytest.raises(ValueError, match="valid"):
        normalize_in_phone(raw)


def test_mask_hides_middle_digits():
    assert mask_phone("+919876543210") == "+91 ••••• ••210"


def test_phone_hash_is_stable_and_keyed(monkeypatch):
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", "pepper-a")
    a = phone_hash("+919876543210")
    assert a == phone_hash("+919876543210") and len(a) == 64
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", "pepper-b")
    assert phone_hash("+919876543210") != a


def test_phone_hash_needs_a_secret(monkeypatch):
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    monkeypatch.setattr(settings, "SESSION_SECRET", None)
    with pytest.raises(RuntimeError):
        phone_hash("+919876543210")
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m pytest newtalk/tests/unit/test_phone.py -q`
Expected: FAIL (`ModuleNotFoundError: newtalk.auth`).

- [ ] **Step 3: Implement**

```python
# newtalk/config/product.py
"""Product rules shared by auth, scheduler and the voice engine."""

TRIAL_DAYS = 5
CALL_MAX_SECONDS = 300      # hard cap per call
CALL_WRAPUP_SECONDS = 270   # start closing line here
CALL_WINDOW_START = "07:00"  # never dial outside this local window
CALL_WINDOW_END = "21:00"
TEST_CALLS_PER_DAY = 2
```

```python
# newtalk/auth/__init__.py
```

```python
# newtalk/auth/phone.py
from __future__ import annotations

import hashlib
import hmac
import re

from newtalk.config import settings

_IN_MOBILE = re.compile(r"^[6-9]\d{9}$")


def normalize_in_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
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
```

Append to `newtalk/config/settings.py` (after `ADMIN_API_KEY`):

```python
PHONE_HASH_PEPPER = os.getenv("PHONE_HASH_PEPPER")
APP_ENV = os.getenv("APP_ENV", "development")  # "production" forbids the console SMS provider
ALLOW_INVITE_LOGIN = os.getenv("ALLOW_INVITE_LOGIN", "1") == "1"
SMS_PROVIDER = os.getenv("SMS_PROVIDER", "console")  # console | msg91
MSG91_AUTHKEY = os.getenv("MSG91_AUTHKEY")
MSG91_OTP_TEMPLATE_ID = os.getenv("MSG91_OTP_TEMPLATE_ID")
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/bin/python -m pytest newtalk/tests/unit/test_phone.py -q` → Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add newtalk/config/product.py newtalk/config/settings.py newtalk/auth newtalk/tests/unit/test_phone.py
git commit -m "feat(auth): phone normalisation, masking, hashing and product constants"
```

---

### Task 2: Data model, migration v4 and repository methods

**Files:**
- Modify: `newtalk/db/models.py` (`User`, new `OtpChallenge`, `TrialLedger`), `newtalk/db/migrations.py`, `newtalk/db/repository.py`
- Test: `newtalk/tests/unit/test_users_repo.py` (append) and `newtalk/tests/unit/test_phone_repo.py` (new)

**Interfaces:**
- Consumes: existing `NewTalkRepository.session_scope()`, `User`, `NotificationChannel`.
- Produces (all on `NewTalkRepository`, times are naive UTC):
  `get_user_by_phone(e164) -> User | None`; `get_or_create_phone_user(e164, now) -> tuple[User, bool]` (bool = created; creates `NotificationChannel` too, `auth_provider="phone"`, `phone_verified_at=now`, `plan="trial"`);
  `start_trial(user_id, now, days, phone_hash) -> bool` (False if ledger already has the hash or trial already started);
  `create_otp_challenge(phone, code_hash, ip, now, expires_at) -> OtpChallenge` (also marks older open challenges for that phone consumed);
  `latest_otp(phone) -> OtpChallenge | None` (most recent, consumed or not); `latest_open_otp(phone) -> OtpChallenge | None` (not consumed);
  `count_otp_sends(*, phone=None, ip=None, since) -> int`; `bump_otp_attempts(challenge_id) -> None`; `consume_otp(challenge_id, now) -> None`.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_phone_repo.py
import datetime
from concurrent.futures import ThreadPoolExecutor

import pytest

from newtalk.db.repository import NewTalkRepository

NOW = datetime.datetime(2026, 12, 8, 6, 0, 0)
PHONE = "+919876543210"


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'p.db'}")
    r.create_tables()
    return r


def test_get_or_create_is_idempotent(repo):
    user, created = repo.get_or_create_phone_user(PHONE, NOW)
    again, created2 = repo.get_or_create_phone_user(PHONE, NOW)
    assert created and not created2 and user.id == again.id
    assert user.plan == "trial" and user.phone_verified_at == NOW
    assert repo.get_channel(user.id) is not None
    assert repo.get_user_by_phone(PHONE).id == user.id


def test_concurrent_first_verify_creates_one_user(repo):
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: repo.get_or_create_phone_user(PHONE, NOW), range(4)))
    assert len({u.id for u, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1


def test_owner_plan_is_set_by_migration(repo):
    assert repo.get_user(1).plan == "owner"


def test_start_trial_once_per_phone_hash(repo):
    user, _ = repo.get_or_create_phone_user(PHONE, NOW)
    assert repo.start_trial(user.id, NOW, 5, "h1") is True
    refreshed = repo.get_user(user.id)
    assert refreshed.trial_started_at == NOW
    assert refreshed.trial_ends_at == NOW + datetime.timedelta(days=5)
    assert repo.start_trial(user.id, NOW, 5, "h1") is False  # already started

    repo.delete_user(user.id)
    again, _ = repo.get_or_create_phone_user(PHONE, NOW)
    assert repo.start_trial(again.id, NOW, 5, "h1") is False  # ledger survives deletion


def test_otp_challenge_lifecycle(repo):
    c1 = repo.create_otp_challenge(PHONE, "hash1", "1.2.3.4", NOW, NOW + datetime.timedelta(minutes=5))
    c2 = repo.create_otp_challenge(PHONE, "hash2", "1.2.3.4", NOW, NOW + datetime.timedelta(minutes=5))
    assert repo.latest_open_otp(PHONE).id == c2.id  # c1 was superseded
    repo.bump_otp_attempts(c2.id)
    assert repo.latest_open_otp(PHONE).attempts == 1
    repo.consume_otp(c2.id, NOW)
    assert repo.latest_open_otp(PHONE) is None
    assert repo.latest_otp(PHONE).id == c2.id
    hour = NOW - datetime.timedelta(hours=1)
    assert repo.count_otp_sends(phone=PHONE, since=hour) == 2
    assert repo.count_otp_sends(ip="1.2.3.4", since=hour) == 2
    assert repo.count_otp_sends(ip="9.9.9.9", since=hour) == 0
    assert c1.id != c2.id
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m pytest newtalk/tests/unit/test_phone_repo.py -q` → Expected: FAIL (`AttributeError: ... get_or_create_phone_user`).

- [ ] **Step 3: Implement models**

In `newtalk/db/models.py`, add to `class User` (after `created_at`):

```python
    phone_e164 = Column(String, unique=True, nullable=True, index=True)
    phone_verified_at = Column(DateTime, nullable=True)
    plan = Column(String, nullable=False, default="trial", server_default="trial")  # trial | owner | paid
    trial_started_at = Column(DateTime, nullable=True)
    trial_ends_at = Column(DateTime, nullable=True)
```

(`server_default="trial"` matters: on a fresh database `create_all` makes `plan` NOT NULL, and migration v3 later inserts the owner row with raw SQL that does not mention `plan`.)

Append two models at the end of the file:

```python
class OtpChallenge(Base):
    __tablename__ = "otp_challenges"

    id = Column(Integer, primary_key=True, autoincrement=True)
    phone_e164 = Column(String, nullable=False, index=True)
    code_hash = Column(String, nullable=False)
    ip = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    consumed_at = Column(DateTime, nullable=True)


class TrialLedger(Base):
    """Salted hash of every phone number that ever started a trial; survives account deletion."""

    __tablename__ = "trial_ledger"

    phone_hash = Column(String, primary_key=True)
    first_trial_at = Column(DateTime, nullable=False)
```

- [ ] **Step 4: Implement migration v4**

In `newtalk/db/migrations.py` add before the registry and register it:

```python
def _migration_v4_phone_trial(engine: Engine):
    """Phone identity + trial columns on users; owner and hand-invited testers are never trial-limited."""
    with engine.begin() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(users)")).fetchall()}
        for col, ddl in [
            ("phone_e164", "VARCHAR"),
            ("phone_verified_at", "DATETIME"),
            ("plan", "VARCHAR NOT NULL DEFAULT 'trial'"),
            ("trial_started_at", "DATETIME"),
            ("trial_ends_at", "DATETIME"),
        ]:
            if col not in cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl}"))
        conn.execute(
            text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone_e164 ON users(phone_e164)")
        )
        conn.execute(
            text("UPDATE users SET plan = 'owner' WHERE id = 1 OR auth_provider IN ('owner', 'invite')")
        )
```

Registry: add `(4, "phone_and_trial", _migration_v4_phone_trial),`.

- [ ] **Step 5: Implement repository methods**

Add imports (`IntegrityError` and `OperationalError` from `sqlalchemy.exc`, `OtpChallenge`, `TrialLedger` from models) and methods in `newtalk/db/repository.py` after `get_user_by_email`:

```python
    def get_user_by_phone(self, e164: str) -> User | None:
        with self.session_scope() as session:
            return session.query(User).filter_by(phone_e164=e164).first()

    def get_or_create_phone_user(
        self, e164: str, now: datetime.datetime
    ) -> tuple[User, bool]:
        for _ in range(3):
            existing = self.get_user_by_phone(e164)
            if existing is not None:
                return existing, False
            try:
                with self.session_scope() as session:
                    user = User(
                        auth_provider="phone",
                        phone_e164=e164,
                        phone_verified_at=now,
                        plan="trial",
                    )
                    session.add(user)
                    session.flush()
                    session.add(NotificationChannel(user_id=user.id, delivery_mode="phone"))
                    return user, True
            except (IntegrityError, OperationalError):
                continue  # lost the race (or the file was briefly locked); the next loop returns the winner
        raise RuntimeError("could not create phone user")

    def start_trial(
        self, user_id: int, now: datetime.datetime, days: int, phone_hash: str
    ) -> bool:
        with self.session_scope() as session:
            user = session.get(User, user_id)
            if user is None or user.trial_started_at is not None:
                return False
            if session.get(TrialLedger, phone_hash) is not None:
                return False
            session.add(TrialLedger(phone_hash=phone_hash, first_trial_at=now))
            user.trial_started_at = now
            user.trial_ends_at = now + datetime.timedelta(days=days)
            return True

    # --- OTP ---

    def create_otp_challenge(
        self,
        phone: str,
        code_hash: str,
        ip: str | None,
        now: datetime.datetime,
        expires_at: datetime.datetime,
    ) -> OtpChallenge:
        with self.session_scope() as session:
            session.query(OtpChallenge).filter(
                OtpChallenge.phone_e164 == phone, OtpChallenge.consumed_at.is_(None)
            ).update({OtpChallenge.consumed_at: now})
            challenge = OtpChallenge(
                phone_e164=phone,
                code_hash=code_hash,
                ip=ip,
                created_at=now,
                expires_at=expires_at,
            )
            session.add(challenge)
            session.flush()
            return challenge

    def latest_otp(self, phone: str) -> OtpChallenge | None:
        with self.session_scope() as session:
            return (
                session.query(OtpChallenge)
                .filter_by(phone_e164=phone)
                .order_by(OtpChallenge.id.desc())
                .first()
            )

    def latest_open_otp(self, phone: str) -> OtpChallenge | None:
        with self.session_scope() as session:
            return (
                session.query(OtpChallenge)
                .filter(OtpChallenge.phone_e164 == phone, OtpChallenge.consumed_at.is_(None))
                .order_by(OtpChallenge.id.desc())
                .first()
            )

    def count_otp_sends(
        self, *, phone: str | None = None, ip: str | None = None, since: datetime.datetime
    ) -> int:
        with self.session_scope() as session:
            query = session.query(OtpChallenge).filter(OtpChallenge.created_at >= since)
            if phone is not None:
                query = query.filter(OtpChallenge.phone_e164 == phone)
            if ip is not None:
                query = query.filter(OtpChallenge.ip == ip)
            return query.count()

    def bump_otp_attempts(self, challenge_id: int) -> None:
        with self.session_scope() as session:
            challenge = session.get(OtpChallenge, challenge_id)
            if challenge is not None:
                challenge.attempts += 1

    def consume_otp(self, challenge_id: int, now: datetime.datetime) -> None:
        with self.session_scope() as session:
            challenge = session.get(OtpChallenge, challenge_id)
            if challenge is not None:
                challenge.consumed_at = now
```

Also in `claim_invite` set `User(auth_provider="invite", plan="owner")` and in `create_user` leave default. In `delete_user` no change needed (ledger is separate).

- [ ] **Step 6: Run to verify it passes, plus the old suite**

Run: `.venv/bin/python -m pytest newtalk/tests/unit/test_phone_repo.py newtalk/tests/unit/test_users_repo.py -q` → Expected: PASS.
Run: `.venv/bin/python -m pytest newtalk/tests/unit -q` → Expected: same pass count as before (invite users are `owner`, so nothing else changes).

- [ ] **Step 7: Commit**

```bash
git add newtalk/db newtalk/tests/unit/test_phone_repo.py
git commit -m "feat(db): phone identity, trial columns, OTP challenges and trial ledger (migration v4)"
```

---

### Task 3: SMS providers

**Files:**
- Create: `newtalk/auth/sms.py`
- Test: `newtalk/tests/unit/test_sms.py`

**Interfaces:**
- Produces: `SmsError(Exception)`; `SmsProvider` (Protocol: `send_otp(phone_e164: str, code: str) -> None`);
  `ConsoleSmsProvider` (`.sent: list[tuple[str, str]]`, logs `OTP for <masked>: <code>` at WARNING — dev only);
  `Msg91Provider(authkey, template_id, client: httpx.Client | None = None)`; `get_sms_provider() -> SmsProvider`
  (`SMS_PROVIDER=msg91` needs both MSG91 settings else `RuntimeError`; `console` is refused when `APP_ENV == "production"`).

- [ ] **Step 1: Confirm the MSG91 request shape.** Open MSG91's current "Send OTP" API docs (use WebSearch for `MSG91 send OTP API v5`). The code below assumes
  `POST https://control.msg91.com/api/v5/otp?template_id=…&mobile=91XXXXXXXXXX&authkey=…&otp=…&otp_expiry=5` returning JSON with `"type": "success"`.
  If the current docs differ (host, param names, auth header), change `URL`/`_params` **and** the test in Step 2 together. Do not change the `SmsProvider` interface.

- [ ] **Step 2: Write the failing test**

```python
# newtalk/tests/unit/test_sms.py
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
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"type": "success"})

    _msg91(handler).send_otp("+919876543210", "654321")
    assert "template_id=tpl-1" in seen["url"] and "mobile=919876543210" in seen["url"]
    assert "otp=654321" in seen["url"]


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500, text="boom"), httpx.Response(200, json={"type": "error", "message": "bad"})],
)
def test_msg91_failure_raises_without_leaking_key(response):
    provider = _msg91(lambda request: response)
    with pytest.raises(sms.SmsError) as exc:
        provider.send_otp("+919876543210", "654321")
    assert "KEY123" not in str(exc.value)


def test_msg91_network_error_is_sms_error():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(sms.SmsError):
        _msg91(handler).send_otp("+919876543210", "654321")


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
```

- [ ] **Step 3: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_sms.py -q` → FAIL (module missing).

- [ ] **Step 4: Implement**

```python
# newtalk/auth/sms.py
from __future__ import annotations

import logging
from typing import Protocol

import httpx

from newtalk.auth.phone import mask_phone
from newtalk.config import settings

logger = logging.getLogger(__name__)


class SmsError(Exception):
    pass


class SmsProvider(Protocol):
    def send_otp(self, phone_e164: str, code: str) -> None: ...


class ConsoleSmsProvider:
    """Development only: prints the OTP to the server log instead of sending an SMS."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_otp(self, phone_e164: str, code: str) -> None:
        self.sent.append((phone_e164, code))
        logger.warning("DEV OTP for %s: %s", mask_phone(phone_e164), code)


class Msg91Provider:
    URL = "https://control.msg91.com/api/v5/otp"

    def __init__(self, authkey: str, template_id: str, client: httpx.Client | None = None):
        self._authkey = authkey
        self._template_id = template_id
        self._client = client or httpx.Client(timeout=10)

    def send_otp(self, phone_e164: str, code: str) -> None:
        params = {
            "template_id": self._template_id,
            "mobile": phone_e164.lstrip("+"),
            "authkey": self._authkey,
            "otp": code,
            "otp_expiry": 5,
        }
        try:
            response = self._client.post(self.URL, params=params, json={})
            body = response.json() if response.content else {}
        except (httpx.HTTPError, ValueError) as exc:
            raise SmsError(f"sms provider unreachable: {type(exc).__name__}") from None
        if response.status_code != 200 or body.get("type") == "error":
            raise SmsError(f"sms provider rejected the request (HTTP {response.status_code})")


def get_sms_provider() -> SmsProvider:
    if settings.SMS_PROVIDER == "msg91":
        if not (settings.MSG91_AUTHKEY and settings.MSG91_OTP_TEMPLATE_ID):
            raise RuntimeError("MSG91_AUTHKEY and MSG91_OTP_TEMPLATE_ID must be set for SMS_PROVIDER=msg91")
        return Msg91Provider(settings.MSG91_AUTHKEY, settings.MSG91_OTP_TEMPLATE_ID)
    if settings.APP_ENV == "production":
        raise RuntimeError("SMS_PROVIDER=console is not allowed when APP_ENV=production")
    return ConsoleSmsProvider()
```

- [ ] **Step 5: Run to verify it passes** — `.venv/bin/python -m pytest newtalk/tests/unit/test_sms.py -q` → PASS.
- [ ] **Step 6: Commit** — `git add newtalk/auth/sms.py newtalk/tests/unit/test_sms.py && git commit -m "feat(auth): SMS provider interface with MSG91 and dev console providers"`

---

### Task 4: OTP service

**Files:**
- Create: `newtalk/auth/otp.py`
- Test: `newtalk/tests/unit/test_otp.py`

**Interfaces:**
- Consumes: repository OTP methods (Task 2), `SmsProvider`/`SmsError` (Task 3), `settings.PHONE_HASH_PEPPER or SESSION_SECRET`.
- Produces: constants `OTP_TTL`, `MAX_ATTEMPTS`, `RESEND_COOLDOWN`, `MAX_SENDS_PER_PHONE_HOUR`, `MAX_SENDS_PER_IP_HOUR`;
  `OtpError(code: str, message: str, retry_after: int | None = None)` with `code ∈ {cooldown, rate_limited, sms_failed, invalid, expired, too_many_attempts}`;
  `request_otp(repo, sms, phone_e164, ip, now=None) -> None`; `verify_otp(repo, phone_e164, code, now=None) -> None` (returns normally only on success).

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_otp.py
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
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_otp.py -q` → FAIL.

- [ ] **Step 3: Implement**

```python
# newtalk/auth/otp.py
from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets

from newtalk.auth.sms import SmsError, SmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

OTP_TTL = datetime.timedelta(minutes=5)
RESEND_COOLDOWN = datetime.timedelta(seconds=30)
MAX_ATTEMPTS = 5
MAX_SENDS_PER_PHONE_HOUR = 3
MAX_SENDS_PER_IP_HOUR = 10
_HOUR = datetime.timedelta(hours=1)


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
    last = repo.latest_otp(phone_e164)
    if last is not None and now - last.created_at < RESEND_COOLDOWN:
        wait = int((RESEND_COOLDOWN - (now - last.created_at)).total_seconds()) + 1
        raise OtpError("cooldown", f"Please wait {wait}s before asking for another code.", wait)
    since = now - _HOUR
    if repo.count_otp_sends(phone=phone_e164, since=since) >= MAX_SENDS_PER_PHONE_HOUR or (
        ip and repo.count_otp_sends(ip=ip, since=since) >= MAX_SENDS_PER_IP_HOUR
    ):
        raise OtpError("rate_limited", "Too many codes requested. Try again in an hour.", 3600)

    code = f"{secrets.randbelow(10**6):06d}"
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
    if challenge.attempts >= MAX_ATTEMPTS:
        raise OtpError("too_many_attempts", "Too many wrong tries. Request a new code.")
    if not hmac.compare_digest(challenge.code_hash, _code_hash(phone_e164, (code or "").strip())):
        repo.bump_otp_attempts(challenge.id)
        raise OtpError("invalid", "That code isn't right. Check the SMS and try again.")
    repo.consume_otp(challenge.id, now)
```

- [ ] **Step 4: Run to verify it passes** — `.venv/bin/python -m pytest newtalk/tests/unit/test_otp.py -q` → PASS.
- [ ] **Step 5: Commit** — `git add newtalk/auth/otp.py newtalk/tests/unit/test_otp.py && git commit -m "feat(auth): OTP request/verify service with cooldown, attempt and rate limits"`

---

### Task 5: Trial and entitlement

**Files:**
- Create: `newtalk/accounts/__init__.py`, `newtalk/accounts/entitlement.py`
- Test: `newtalk/tests/unit/test_entitlement.py`

**Interfaces:**
- Produces: `TrialState(status: str, ends_at: datetime | None, days_left: int)` with `status ∈ {"not_started", "active", "expired", "unlimited"}`;
  `trial_state(user, now) -> TrialState`; `is_entitled(user, now) -> bool` (`unlimited` for plans `owner`/`paid`).

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_entitlement.py
import datetime
from types import SimpleNamespace

from newtalk.accounts.entitlement import is_entitled, trial_state

NOW = datetime.datetime(2026, 12, 8, 6, 0, 0)


def user(plan="trial", started=None, ends=None):
    return SimpleNamespace(plan=plan, trial_started_at=started, trial_ends_at=ends)


def test_not_started_is_not_entitled():
    state = trial_state(user(), NOW)
    assert state.status == "not_started" and state.days_left == 0
    assert not is_entitled(user(), NOW)


def test_active_counts_days_up():
    u = user(started=NOW, ends=NOW + datetime.timedelta(days=5))
    state = trial_state(u, NOW)
    assert state.status == "active" and state.days_left == 5 and is_entitled(u, NOW)
    later = NOW + datetime.timedelta(days=4, hours=1)
    assert trial_state(u, later).days_left == 1


def test_expired_exactly_at_end():
    u = user(started=NOW, ends=NOW + datetime.timedelta(days=5))
    end = NOW + datetime.timedelta(days=5)
    assert trial_state(u, end).status == "expired" and not is_entitled(u, end)


def test_owner_and_paid_are_unlimited():
    for plan in ("owner", "paid"):
        assert trial_state(user(plan=plan), NOW).status == "unlimited"
        assert is_entitled(user(plan=plan), NOW)
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_entitlement.py -q` → FAIL.

- [ ] **Step 3: Implement**

```python
# newtalk/accounts/__init__.py
```

```python
# newtalk/accounts/entitlement.py
from __future__ import annotations

import datetime
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class TrialState:
    status: str
    ends_at: datetime.datetime | None
    days_left: int


def trial_state(user, now: datetime.datetime) -> TrialState:
    if user.plan in ("owner", "paid"):
        return TrialState("unlimited", None, 0)
    if user.trial_started_at is None or user.trial_ends_at is None:
        return TrialState("not_started", None, 0)
    if now >= user.trial_ends_at:
        return TrialState("expired", user.trial_ends_at, 0)
    days_left = math.ceil((user.trial_ends_at - now).total_seconds() / 86400)
    return TrialState("active", user.trial_ends_at, days_left)


def is_entitled(user, now: datetime.datetime) -> bool:
    return trial_state(user, now).status in ("active", "unlimited")
```

- [ ] **Step 4: Run to verify it passes** → PASS.
- [ ] **Step 5: Commit** — `git add newtalk/accounts newtalk/tests/unit/test_entitlement.py && git commit -m "feat(accounts): trial state and entitlement rules"`

---

### Task 6: Auth routes, `/api/me` changes, consent starts the trial

**Files:**
- Modify: `newtalk/api/routes.py`
- Test: `newtalk/tests/unit/test_auth_routes.py` (new); update `test_api.py`/`test_dashboard_routes.py` only if they assert Telegram fields in `/api/me` (the fields are removed).

**Interfaces:**
- Consumes: `normalize_in_phone`, `mask_phone`, `phone_hash`, `request_otp`, `verify_otp`, `OtpError`, `get_sms_provider`, `trial_state`, `is_entitled`, `TRIAL_DAYS`, `repo.get_or_create_phone_user`, `repo.start_trial`.
- Produces HTTP:
  - `POST /api/auth/otp/request` `{phone}` → `200 {"sent": true, "retry_after": 30}`; `422` bad number (`detail` string); `429` (+`Retry-After`) for `cooldown`/`rate_limited`; `502` for `sms_failed`.
  - `POST /api/auth/otp/verify` `{phone, code}` → `200 {"user_id", "is_new", "onboarding_complete"}` + session cookie; `400` for `invalid|expired|too_many_attempts` with `{"detail": {"code", "message"}}`.
  - `GET /api/me` adds `phone_masked`, `trial: {status, ends_at (ISO|null), days_left}`, `entitled: bool`, `onboarding_complete: bool`; **removes** `telegram_linked`, `delivery_mode`.
  - `POST /api/me/consent {granted: true}` starts the trial once (via `start_trial`) when the user has a phone.
  - `POST /api/session` (invite) → `404` when `settings.ALLOW_INVITE_LOGIN` is false.
  - Dependency `get_sms()` (overridable in tests) returning `get_sms_provider()` lazily.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_auth_routes.py
import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from newtalk.api import routes, security
from newtalk.api.routes import router
from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

PHONE = "98765 43210"
E164 = "+919876543210"
PROFILE = {
    "call_name": "Asha", "interests": ["markets"], "call_time": "07:30",
    "language": "hinglish", "timezone": "Asia/Kolkata",
}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    security.login_limiter._events.clear()


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'a.db'}")
    r.create_tables()
    return r


@pytest.fixture
def sms():
    return ConsoleSmsProvider()


@pytest.fixture
def client(repo, sms):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    app.dependency_overrides[routes.get_sms] = lambda: sms
    return TestClient(app)


def sign_in(client, sms):
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 200
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "code": sms.sent[-1][1]})
    assert r.status_code == 200, r.text
    return r.json()


def test_full_signup_flow_and_trial_starts_on_consent(client, sms, repo):
    first = sign_in(client, sms)
    assert first["is_new"] is True and first["onboarding_complete"] is False
    me = client.get("/api/me").json()
    assert me["phone_masked"] == "+91 ••••• ••210"
    assert me["trial"]["status"] == "not_started" and me["entitled"] is False
    assert "telegram_linked" not in me

    assert client.put("/api/me", json=PROFILE).status_code == 200
    assert client.post("/api/me/consent", json={"granted": True}).status_code == 200
    me = client.get("/api/me").json()
    assert me["trial"]["status"] == "active" and me["trial"]["days_left"] == 5
    assert me["entitled"] is True and me["onboarding_complete"] is True


def test_returning_user_is_not_new(client, sms, repo):
    first = sign_in(client, sms)
    client.delete("/api/session")
    with repo.session_scope() as s:  # skip the resend cooldown; it is covered in test_otp.py
        s.execute(text("DELETE FROM otp_challenges"))
    second = sign_in(client, sms)
    assert first["user_id"] == second["user_id"] and second["is_new"] is False


def test_request_inside_cooldown_is_429_with_retry_after(client, sms):
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 200
    r = client.post("/api/auth/otp/request", json={"phone": PHONE})
    assert r.status_code == 429 and "retry-after" in {k.lower() for k in r.headers}


def test_invalid_phone_is_422_with_friendly_message(client):
    r = client.post("/api/auth/otp/request", json={"phone": "12345"})
    assert r.status_code == 422 and "valid" in r.json()["detail"]


def test_wrong_code_is_400_with_code(client, sms):
    client.post("/api/auth/otp/request", json={"phone": PHONE})
    wrong = "000000" if sms.sent[-1][1] != "000000" else "111111"
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "code": wrong})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid"


def test_sms_outage_is_502(client, monkeypatch):
    class Down:
        def send_otp(self, phone, code):
            from newtalk.auth.sms import SmsError
            raise SmsError("down")

    client.app.dependency_overrides[routes.get_sms] = lambda: Down()
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 502


def test_deleted_account_cannot_restart_trial(client, sms, repo):
    sign_in(client, sms)
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    assert client.request("DELETE", "/api/me", json={"confirm": True}).status_code == 200

    # sign up again with the same number (skip cooldown by clearing the table)
    with repo.session_scope() as s:
        s.execute(text("DELETE FROM otp_challenges"))
    sign_in(client, sms)
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    me = client.get("/api/me").json()
    assert me["trial"]["status"] == "not_started" and me["entitled"] is False


def test_invite_login_can_be_disabled(client, repo, monkeypatch):
    code = repo.create_invite_code().code
    assert client.post("/api/session", json={"code": code}).status_code == 200
    monkeypatch.setattr(settings, "ALLOW_INVITE_LOGIN", False)
    assert client.post("/api/session", json={"code": code}).status_code == 404
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_auth_routes.py -q` → FAIL (`routes.get_sms` missing).

- [ ] **Step 3: Implement** in `newtalk/api/routes.py`:

Imports to add: `import datetime`, `from newtalk.accounts.entitlement import is_entitled, trial_state`, `from newtalk.auth.otp import OtpError, request_otp, verify_otp`, `from newtalk.auth.phone import mask_phone, normalize_in_phone, phone_hash`, `from newtalk.auth.sms import get_sms_provider`, `from newtalk.config import settings`, `from newtalk.config.product import TRIAL_DAYS`. Remove the `link_url` import and the `/me/telegram` routes (GET/DELETE) and `_telegram_client` — Telegram leaves the user surface now; the module `newtalk/notify/telegram.py` and `ring.py` Telegram code are deleted in Part 4.

```python
def get_sms():
    return get_sms_provider()


class PhoneIn(BaseModel):
    phone: str = Field(max_length=32)


class VerifyIn(PhoneIn):
    code: str = Field(max_length=12)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _phone_or_422(raw: str) -> str:
    try:
        return normalize_in_phone(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/auth/otp/request")
def otp_request(body: PhoneIn, request: Request, repo: NewTalkRepository = Depends(get_repo), sms=Depends(get_sms)):
    phone = _phone_or_422(body.phone)
    try:
        request_otp(repo, sms, phone, _client_ip(request))
    except OtpError as err:
        status = {"cooldown": 429, "rate_limited": 429, "sms_failed": 502}.get(err.code, 400)
        headers = {"Retry-After": str(err.retry_after)} if err.retry_after else None
        raise HTTPException(status_code=status, detail=err.message, headers=headers) from None
    return {"sent": True, "retry_after": 30}


@router.post("/auth/otp/verify")
def otp_verify(body: VerifyIn, request: Request, response: Response, repo: NewTalkRepository = Depends(get_repo)):
    if not login_limiter.hit(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    phone = _phone_or_422(body.phone)
    try:
        verify_otp(repo, phone, body.code)
    except OtpError as err:
        raise HTTPException(status_code=400, detail={"code": err.code, "message": err.message}) from None
    user, created = repo.get_or_create_phone_user(phone, datetime.datetime.utcnow())
    response.set_cookie(
        COOKIE_NAME, sign_session(user.id), max_age=SESSION_TTL_SECONDS,
        httponly=True, samesite="lax", secure=_is_https(request),
    )
    profile = repo.get_profile(user.id)
    return {
        "user_id": user.id,
        "is_new": created,
        "onboarding_complete": bool(profile and profile.consented_at),
    }
```

In `sign_in` (invite): first line `if not settings.ALLOW_INVITE_LOGIN: raise HTTPException(status_code=404, detail="Not found")`.

Replace `_me_view`:

```python
def _me_view(user, repo: NewTalkRepository) -> dict:
    profile = repo.get_profile(user.id)
    now = datetime.datetime.utcnow()
    trial = trial_state(user, now)
    return {
        "user_id": user.id,
        "phone_masked": mask_phone(user.phone_e164) if user.phone_e164 else None,
        "profile": _profile_view(profile),
        "defaults": {"language": DEFAULT_LANGUAGE, "timezone": DEFAULT_TIMEZONE},
        "consented": bool(profile and profile.consented_at),
        "paused": bool(profile and profile.paused),
        "onboarding_complete": bool(profile and profile.consented_at),
        "trial": {
            "status": trial.status,
            "ends_at": trial.ends_at.isoformat() + "Z" if trial.ends_at else None,
            "days_left": trial.days_left,
        },
        "entitled": is_entitled(user, now),
    }
```

`set_consent` route: after `repo.set_consent(...)`:

```python
    if body.granted and user.phone_e164:
        repo.start_trial(user.id, datetime.datetime.utcnow(), TRIAL_DAYS, phone_hash(user.phone_e164))
    user = repo.get_user(user.id)
    return _me_view(user, repo)
```

(`_me_view(user, repo)` must use the refreshed user so the response shows the trial.) Also make `_me_view` callers in `put_me`/`set_pause` pass `repo.get_user(user.id)`.

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/bin/python -m pytest newtalk/tests/unit/test_auth_routes.py -q` → PASS.
Run: `.venv/bin/python -m pytest newtalk/tests/unit -q` → fix any existing test that referenced removed Telegram fields (`telegram_linked`, `/api/me/telegram`) by deleting those assertions/tests; no other behaviour should change.

- [ ] **Step 5: Commit** — `git add newtalk/api newtalk/tests/unit && git commit -m "feat(api): phone OTP sign-in, trial start on consent, /api/me trial state"`

---

### Task 7: Scheduler skips non-entitled users

**Files:**
- Modify: `newtalk/scheduler/ring.py` (inside `tick`, start of the per-profile loop body)
- Test: `newtalk/tests/unit/test_ring.py` (append)

**Interfaces:** Consumes `is_entitled`. Produces: `tick()` never claims a slot, assembles or rings for users whose trial is `not_started`/`expired`; stats unchanged for entitled users.

- [ ] **Step 1: Write the failing test** (append to `test_ring.py`; reuse that file's `repo`, `fake_assemble`, `FakeTelegram`, `IST`, and whatever helper it uses to build a ready user — read the top of the file and the first existing ring test, then mirror its setup exactly, creating the user with `repo.get_or_create_phone_user("+919876543210", now)` instead of an invite code):

```python
def test_expired_trial_user_is_never_rung(repo):
    now = datetime.datetime(2026, 12, 8, 2, 0, tzinfo=datetime.timezone.utc)  # 07:30 IST
    user, _ = repo.get_or_create_phone_user("+919876543210", now.replace(tzinfo=None))
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], call_time="07:30",
                        language="en", timezone="Asia/Kolkata")
    repo.set_consent(user.id, True)
    repo.update_channel(user.id, telegram_chat_id="42")
    repo.start_trial(user.id, now.replace(tzinfo=None) - datetime.timedelta(days=6), 5, "h-expired")
    tg = FakeTelegram()
    stats = tick(repo, now=now, client=tg, assemble=fake_assemble)
    assert stats["assembled"] == 0 and stats["rung"] == 0 and tg.sent == []
    assert repo.get_call_attempt(user.id, now.astimezone(IST).date(), "scheduled") is None
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_ring.py -q -k expired_trial` → FAIL (a slot is claimed).

- [ ] **Step 3: Implement** — in `tick`, right after `uid = profile.user_id`:

```python
        user = repo.get_user(uid)
        if user is None or not is_entitled(user, now.astimezone(datetime.timezone.utc).replace(tzinfo=None)):
            continue
```
and `from newtalk.accounts.entitlement import is_entitled` at the top.

- [ ] **Step 4: Run to verify it passes** — `.venv/bin/python -m pytest newtalk/tests/unit/test_ring.py -q` → all PASS (existing ring tests use invite users → `owner` plan → unaffected).
- [ ] **Step 5: Commit** — `git add newtalk/scheduler/ring.py newtalk/tests/unit/test_ring.py && git commit -m "feat(scheduler): never ring users outside their trial"`

---

### Task 8: Dashboard rewrite — login, OTP, onboarding, home

**Files:**
- Modify: `newtalk/web/index.html`, `newtalk/web/app.js`, `newtalk/web/style.css`
- Test: manual browser verification (Step 6) + `newtalk/tests/unit/test_web_static.py` (new, static checks)

**Interfaces:**
- Consumes: Task 6 HTTP contract; existing helpers in `app.js` (`h`, `api`, `toast`, `detailText`, `fieldErrors`, `I18N`, `t`, `uiLang`, `detectTimezone`, `draftFrom`, the interest-chip/time/language/consent builders currently inside `dashboard()` at ~lines 203–300, `callsCard`).
- Produces: hash routes `#/login` (phone, accepts `?phone=` prefill used by the landing page in Part 2), `#/otp`, `#/onboarding/1..3`, `#/home`. Guard: no cookie → `#/login`; signed in but not `onboarding_complete` → `#/onboarding/1`; otherwise `#/home`.

Screen contract (build with the existing `h()` helper; reuse existing CSS variables/cards):
1. **Login** — one field (`inputmode="numeric"`, `autocomplete="tel-national"`, placeholder `98765 43210`, fixed "+91" prefix chip), primary button "Send code", line "Free for 5 days · no card · 5 min a day". On 422 show `detail` under the field.
2. **OTP** — six boxes (single `<input autocomplete="one-time-code" maxlength="6" inputmode="numeric">` is acceptable and better for SMS autofill), auto-submit at 6 digits, resend button disabled with a live countdown from `retry_after` (30 s), "Change number" link. Map `error.code`: `invalid`→"That code isn't right", `expired`→"Code expired — resend", `too_many_attempts`→"Too many tries — resend".
3. **Onboarding** — step 1 name + language; step 2 topics (chips from `GET /api/topics`) + optional free text ("Anything specific? e.g. Nifty, RCB, semiconductors"); step 3 call time (5-minute steps, default 07:30, helper text "We only call between 7 am and 9 pm") + consent checkbox with the exact copy below + "Start my free 5 days". Steps 1–2 only advance client-side; one `PUT /api/me` then `POST /api/me/consent {granted:true}` happens on the final button.
   Consent copy (EN): "I agree that NewzRing may call this number every day at the time I chose to read me a news briefing (max 5 minutes). I can pause or stop any time in the app or by pressing 9 on a call." Provide a Hindi version in `I18N.hi`.
4. **Home** — trial banner (`trial.status`: `active` → "Day X of 5 · N days left", `expired` → "Your free trial has ended — join the waitlist" with a mailto/placeholder button, `not_started` never shown here); card "Next call: tomorrow 07:30 (Hinglish)"; edit-interests card (reuses the onboarding step 2 form); pause toggle; "Call me now" button (temporarily still uses `POST /api/me/call` → browser call page; Part 4 turns it into a real phone call); recent calls card (`callsCard`); "Delete my account" in a collapsed "Privacy" section.
5. Remove every Telegram control and string (`refreshTelegram`, `startTelegramPolling`, `state.telegram`).

- [ ] **Step 1: Static-check test first**

```python
# newtalk/tests/unit/test_web_static.py
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def test_dashboard_has_phone_login_and_no_telegram():
    js = (WEB / "app.js").read_text()
    html = (WEB / "index.html").read_text()
    assert "/auth/otp/request" in js and "/auth/otp/verify" in js
    assert "telegram" not in js.lower() and "telegram" not in html.lower()
    assert "NewzRing" in html
    assert 'autocomplete="one-time-code"' in js.replace("'", '"') or "one-time-code" in js


def test_dashboard_loads_no_third_party_assets():
    for name in ("index.html", "app.js", "style.css"):
        text = (WEB / name).read_text()
        assert "https://" not in text.replace("https://wa.me", ""), name
```

Run it: `.venv/bin/python -m pytest newtalk/tests/unit/test_web_static.py -q` → FAIL.

- [ ] **Step 2: Update `index.html`** — `<title>NewzRing — your daily news call</title>`, brand text "NewzRing" (small "by Jiya" is fine), keep `<script src="app.js">`, keep language toggle, keep the toast node.

- [ ] **Step 3: Implement the router and the two auth screens in `app.js`**

```javascript
const route = () => (location.hash.replace(/^#\/?/, "") || "").split("?")[0];
const routeParams = () => new URLSearchParams((location.hash.split("?")[1]) || "");
const go = (path) => { location.hash = "#/" + path; };

const auth = { phone: "", retryAt: 0 };

async function boot() {
  try {
    state.me = await api("GET", "/me");
  } catch (e) {
    state.me = null;
  }
  const r = route();
  if (!state.me) return r === "otp" && auth.phone ? render() : (r === "login" ? render() : go("login"));
  if (!state.me.onboarding_complete) return r.startsWith("onboarding") ? render() : go("onboarding/1");
  return r === "home" ? render() : go("home");
}
window.addEventListener("hashchange", boot);

function loginScreen() {
  const prefill = (routeParams().get("phone") || "").replace(/\D/g, "").slice(-10);
  const input = h("input", { type: "tel", inputmode: "numeric", autocomplete: "tel-national",
    placeholder: "98765 43210", maxlength: "13", value: prefill, "aria-label": t("phone") });
  const err = h("p", { class: "error", role: "alert" });
  const send = h("button", { class: "primary", onclick: async () => {
    err.textContent = "";
    send.disabled = true;
    try {
      const res = await api("POST", "/auth/otp/request", { phone: input.value });
      auth.phone = input.value;
      auth.retryAt = Date.now() + (res.retry_after || 30) * 1000;
      go("otp");
    } catch (e) {
      err.textContent = detailText(e.data) || t("sendFailed");
    } finally { send.disabled = false; }
  } }, t("sendCode"));
  input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") send.click(); });
  return h("section", { class: "card" },
    h("h1", {}, t("loginTitle")), h("p", { class: "muted" }, t("loginSub")),
    h("div", { class: "phone-row" }, h("span", { class: "prefix" }, "+91"), input),
    err, send, h("p", { class: "muted small" }, t("loginFine")));
}

function otpScreen() {
  const code = h("input", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6",
    placeholder: "••••••", "aria-label": t("otpLabel"), class: "otp" });
  const err = h("p", { class: "error", role: "alert" });
  const resend = h("button", { class: "ghost" }, "");
  const verify = async () => {
    if (code.value.length !== 6) return;
    err.textContent = "";
    try {
      const res = await api("POST", "/auth/otp/verify", { phone: auth.phone, code: code.value });
      state.me = await api("GET", "/me");
      go(res.onboarding_complete ? "home" : "onboarding/1");
    } catch (e) {
      const d = e.data && e.data.detail;
      err.textContent = (d && d.code && t("otp_" + d.code)) || detailText(e.data) || t("sendFailed");
      code.value = "";
    }
  };
  code.addEventListener("input", () => { code.value = code.value.replace(/\D/g, ""); if (code.value.length === 6) verify(); });
  const tick = () => {
    const left = Math.max(0, Math.ceil((auth.retryAt - Date.now()) / 1000));
    resend.disabled = left > 0;
    resend.textContent = left > 0 ? `${t("resendIn")} ${left}s` : t("resend");
    if (left > 0) setTimeout(tick, 500);
  };
  resend.addEventListener("click", async () => {
    try {
      const res = await api("POST", "/auth/otp/request", { phone: auth.phone });
      auth.retryAt = Date.now() + (res.retry_after || 30) * 1000;
      tick();
    } catch (e) { err.textContent = detailText(e.data) || t("sendFailed"); }
  });
  tick();
  return h("section", { class: "card" },
    h("h1", {}, t("otpTitle")), h("p", { class: "muted" }, `${t("otpSub")} +91 ${auth.phone}`),
    code, err, resend,
    h("button", { class: "ghost", onclick: () => go("login") }, t("changeNumber")));
}
```
(`api()` must expose parsed error data as `e.data` — read the existing `api()` at `app.js:21-37` and adapt the property name if it differs.) Add `I18N` keys for EN and HI: `phone, sendCode, sendFailed, loginTitle ("Get your daily news call"), loginSub, loginFine ("Free for 5 days · no card · 5 min a day"), otpTitle, otpSub, otpLabel, resend, resendIn, changeNumber, otp_invalid, otp_expired, otp_too_many_attempts`.

- [ ] **Step 4: Implement onboarding (3 steps) and home** by moving the existing chip/time/language/consent builders out of `dashboard()` into `onboardingStep(n)` and `homeScreen()`; wire the final onboarding button:

```javascript
async function finishOnboarding(draft) {
  await api("PUT", "/me", {
    call_name: draft.call_name, interests: draft.interests, free_text: draft.free_text || null,
    call_time: draft.call_time, language: draft.language, timezone: draft.timezone,
  });
  state.me = await api("POST", "/me/consent", { granted: true });
  go("home");
}
```
Field errors from `PUT /me` (422) must be shown next to the failing field using the existing `fieldErrors()` helper and must send the user back to the step that owns that field.

- [ ] **Step 5: Style** — extend `style.css` with `.phone-row`, `.prefix`, `.otp` (large, letter-spaced, 44px+ tap target), `.error`, step indicator, trial banner. Keep the existing design tokens; no external assets.

- [ ] **Step 6: Verify in a browser** (use the built-in browser pane or Chrome DevTools MCP):
  1. `SMS_PROVIDER=console SESSION_SECRET=dev PIPELINE_HOURS=off .venv/bin/python -m newtalk.scheduler.daily_job` against a **copy DB**: `DATABASE_URL=sqlite:////tmp/newzring_dev.db`.
  2. Open `http://localhost:8000/app/`, enter `98765 43210`, read the code from the server log line `DEV OTP for +91 ••••• ••210: ######`, finish onboarding, confirm the home banner says "5 days left".
  3. Wrong code → inline error; resend countdown works; refresh on `#/home` stays signed in; at 375 px width there is no horizontal scroll; Hindi toggle translates every new string.
  4. Run `.venv/bin/python -m pytest newtalk/tests/unit -q` → all PASS.

- [ ] **Step 7: Commit** — `git add newtalk/web newtalk/tests/unit/test_web_static.py && git commit -m "feat(web): phone login, OTP, 3-step onboarding and trial home"`

---

### Task 9: Docs, env and handoff

**Files:** Modify `newtalk/.env.example`, `CLAUDE.md`, `DEPLOY.md`.

- [ ] **Step 1:** Add to `.env.example`: `APP_ENV=development`, `SMS_PROVIDER=console  # console | msg91`, `MSG91_AUTHKEY=`, `MSG91_OTP_TEMPLATE_ID=`, `PHONE_HASH_PEPPER=  # 32+ random chars; never rotate once users exist`, `ALLOW_INVITE_LOGIN=1  # set 0 in production`. Mark the Telegram variables "removed in Part 4".
- [ ] **Step 2:** In `CLAUDE.md` replace the "Users sign in at /app/ with a personal invite code" paragraph with the phone-OTP + trial flow and list the new env vars; mention `newtalk/auth`, `newtalk/accounts`, `newtalk/config/product.py`.
- [ ] **Step 3:** In `DEPLOY.md` step 4 ("Invite people") note that invites are for testers only and production uses `ALLOW_INVITE_LOGIN=0`, `SMS_PROVIDER=msg91`, `APP_ENV=production`.
- [ ] **Step 4:** Run the full suite: `.venv/bin/python -m pytest newtalk/tests/unit -q` → PASS.
- [ ] **Step 5: Commit** — `git add -A newtalk/.env.example CLAUDE.md DEPLOY.md && git commit -m "docs: phone auth and trial configuration"`

---

## Definition of done
- [ ] `.venv/bin/python -m pytest newtalk/tests/unit -q` is green; no test touches `newtalk.db`.
- [ ] From a clean DB: phone → OTP (dev console) → onboarding → home works in a real browser at 375 px and desktop, EN and HI.
- [ ] Deleting an account and re-signing up with the same number gives **no** new trial.
- [ ] `grep -ri telegram newtalk/web newtalk/api` returns nothing.
- [ ] Production guard works: `APP_ENV=production SMS_PROVIDER=console` refuses to start the OTP endpoint with a clear error.

## Hand-off to the next parts
- Part 2 links its CTA to `/app/#/login?phone=<digits>` (implemented here).
- Part 4 needs: `users.phone_e164`, `is_entitled`, `product.CALL_*` constants, and `SmsProvider` — which gains `send_notice(...)` there.
- Known leftovers on purpose: `notify/telegram.py`, Telegram branches in `ring.py`, `/api/me/call` browser flow (all replaced in Part 4).
