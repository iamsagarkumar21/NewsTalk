import datetime
import sqlite3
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
    assert repo.claim_otp_attempt(c2.id, 5) is True
    assert repo.latest_open_otp(PHONE).attempts == 1
    assert repo.consume_otp_once(c2.id, NOW) is True
    assert repo.latest_open_otp(PHONE) is None
    assert repo.latest_otp(PHONE).id == c2.id
    hour = NOW - datetime.timedelta(hours=1)
    assert repo.count_otp_sends(phone=PHONE, since=hour) == 2
    assert repo.count_otp_sends(ip="1.2.3.4", since=hour) == 2
    assert repo.count_otp_sends(ip="9.9.9.9", since=hour) == 0
    assert c1.id != c2.id


def _user_columns_and_indexes(path):
    con = sqlite3.connect(path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
        idx = {r[1]: r[2] for r in con.execute("PRAGMA index_list(users)")}
    finally:
        con.close()
    return cols, idx


NEW_COLS = {"phone_e164", "phone_verified_at", "plan", "trial_started_at", "trial_ends_at"}


def test_fresh_db_has_phone_columns_and_unique_index(tmp_path):
    path = tmp_path / "fresh.db"
    NewTalkRepository(f"sqlite:///{path}").create_tables()
    cols, idx = _user_columns_and_indexes(path)
    assert NEW_COLS <= cols
    assert idx.get("ix_users_phone_e164") == 1  # unique


def test_pre_v4_db_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, email VARCHAR UNIQUE,
            auth_provider VARCHAR NOT NULL, created_at DATETIME);
        INSERT INTO users (id, auth_provider) VALUES (1, 'owner'), (2, 'invite'), (3, 'google');
        """
    )
    con.commit()
    con.close()
    NewTalkRepository(f"sqlite:///{path}").create_tables()
    cols, idx = _user_columns_and_indexes(path)
    assert NEW_COLS <= cols
    assert idx.get("ix_users_phone_e164") == 1
    repo = NewTalkRepository(f"sqlite:///{path}")
    assert repo.get_user(1).plan == "owner"
    assert repo.get_user(2).plan == "owner"
    assert repo.get_user(3).plan == "trial"


def test_purge_otp_challenges_removes_only_old_rows(repo):
    old = NOW - datetime.timedelta(hours=30)
    repo.create_otp_challenge(PHONE, "old", "1.2.3.4", old, old + datetime.timedelta(minutes=5))
    repo.create_otp_challenge("+919000000001", "new", "1.2.3.4", NOW, NOW + datetime.timedelta(minutes=5))
    assert repo.purge_otp_challenges(NOW - datetime.timedelta(hours=24)) == 1
    assert repo.latest_otp(PHONE) is None
    assert repo.latest_otp("+919000000001") is not None


def test_ledger_blocked_signup_is_marked_expired_and_regrant_is_stable(repo):
    first, _ = repo.get_or_create_phone_user(PHONE, NOW)
    assert repo.start_trial(first.id, NOW, 5, "h1") is True
    repo.delete_user(first.id)
    again, _ = repo.get_or_create_phone_user(PHONE, NOW)
    later = NOW + datetime.timedelta(days=1)
    assert repo.start_trial(again.id, later, 5, "h1") is False
    u = repo.get_user(again.id)
    assert u.trial_started_at == later and u.trial_ends_at == later  # reads 'expired'
    assert repo.start_trial(again.id, later + datetime.timedelta(days=1), 5, "h1") is False
    assert repo.get_user(again.id).trial_ends_at == later


def test_v5_call_columns_exist_and_migration_is_idempotent(repo):
    from sqlalchemy import text

    from newtalk.db.migrations import migrate

    with repo.engine.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(call_attempts)")).fetchall()}
        ucols = {r[1] for r in conn.execute(text("PRAGMA table_info(users)")).fetchall()}
    assert {"provider_call_id", "duration_s"} <= cols and "trial_end_notified_at" in ucols
    migrate(repo.engine)
    migrate(repo.engine)


def test_attempt_lookup_helpers(repo):
    user, _ = repo.get_or_create_phone_user(PHONE, NOW)
    attempt = repo.claim_call_slot(user.id, NOW.date(), "scheduled", None)
    repo.update_call_attempt(attempt.id, status="dialing", provider_call_id="CA1", rung_at=NOW)
    assert repo.get_attempt(attempt.id).provider_call_id == "CA1"
    assert repo.get_attempt_by_provider_id("CA1").id == attempt.id
    assert repo.get_attempt_by_provider_id("nope") is None
    assert repo.count_dialing_since(NOW - datetime.timedelta(minutes=1)) == 1
    assert repo.count_dialing_since(NOW + datetime.timedelta(minutes=1)) == 0
