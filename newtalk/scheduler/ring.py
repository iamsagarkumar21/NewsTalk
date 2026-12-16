"""Minute-tick call scheduler: assemble at T-10, dial at T, retry once, then one SMS.

Every decision is driven by DB state (`call_attempts`), so restarts and duplicate ticks are safe:
the unique (user, local date, slot) key guarantees one scheduled call, one retry and one SMS per day.
`_dial` is the only place that places a call, and it is reached only through `can_dial`.

State per local day: scheduled: (none) -> ready -> dialing -> answered -> completed | missed | failed | skipped.
`retry` follows the same states and is created only after `scheduled` has been missed for RETRY_AFTER;
`sms` is claimed once after `retry` is missed.
"""

from __future__ import annotations

import datetime
import logging
from typing import Callable
from zoneinfo import ZoneInfo

from newtalk.api.security import issue_call_token
from newtalk.composer.user_briefing import assemble_user_briefing
from newtalk.config import settings
from newtalk.config.product import TEST_CALLS_PER_DAY
from newtalk.db.repository import NewTalkRepository
from newtalk.telephony.dial_policy import can_dial
from newtalk.telephony.provider import TelephonyError

logger = logging.getLogger(__name__)

PRE_ASSEMBLE = datetime.timedelta(minutes=10)
LATE_GRACE = datetime.timedelta(minutes=15)
DIAL_TIMEOUT = datetime.timedelta(minutes=3)
RETRY_AFTER = datetime.timedelta(minutes=10)
MAX_ASSEMBLE_PER_TICK = 10

_budget_warned: set[datetime.date] = set()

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
        call_id = telephony.place_call(
            to_e164=user.phone_e164, token=token, attempt_id=attempt.id
        )
    except TelephonyError as exc:
        if exc.retryable:
            return "retry_later"
        repo.update_call_attempt(attempt.id, status="failed", detail=str(exc)[:200])
        return "failed"
    repo.update_call_attempt(
        attempt.id, status="dialing", rung_at=_naive_utc(now), provider_call_id=call_id
    )
    return "dialed"


def _budget_exhausted(repo, local_date: datetime.date) -> bool:
    """True once the day's talk time reaches MAX_DAILY_CALL_MINUTES (warns once per day)."""
    if repo.daily_call_minutes(local_date) < settings.MAX_DAILY_CALL_MINUTES:
        return False
    if local_date not in _budget_warned:
        _budget_warned.add(local_date)
        logger.warning(
            "Daily call budget of %d minutes reached for %s; new calls are deferred",
            settings.MAX_DAILY_CALL_MINUTES, local_date,
        )
    return True


def _dial_ready_attempt(
    repo, telephony, user, profile, attempt, now, enabled, late_by, stats, retry: bool, local_date=None
) -> None:
    if telephony is None or attempt is None or attempt.status != "ready":
        return
    if late_by > LATE_GRACE:
        repo.update_call_attempt(attempt.id, status="failed", detail="too late to ring")
        stats["failed"] += 1
        return
    decision = can_dial(user, profile, now, calls_enabled=enabled)
    if not decision.ok:
        if decision.reason == "kill_switch":
            return  # stays ready; resumes if the switch is turned back on within the grace period
        repo.update_call_attempt(attempt.id, status="skipped", detail=decision.reason)
        stats["skipped"] += 1
        return
    if local_date is not None and _budget_exhausted(repo, local_date):
        stats["deferred"] += 1  # stays ready; goes out only if the budget frees up within the grace period
        return
    outcome = _dial(repo, telephony, user, attempt, now)
    if outcome == "dialed":
        stats["dialed"] += 1
        if retry:
            stats["retried"] += 1
    elif outcome == "failed":
        stats["failed"] += 1


def start_test_call(
    user_id: int,
    repo: NewTalkRepository,
    telephony,
    assemble: Callable | None = None,
    now: datetime.datetime | None = None,
) -> dict:
    """On-demand phone call (dashboard 'Call me now'): at most TEST_CALLS_PER_DAY per local day."""
    assemble = assemble or assemble_user_briefing
    now = now or datetime.datetime.now(datetime.timezone.utc)
    user, profile = repo.get_user(user_id), repo.get_profile(user_id)
    decision = can_dial(user, profile, now, calls_enabled=settings.CALLS_ENABLED)
    if not decision.ok:
        return {
            "error": TEST_CALL_ERRORS.get(
                decision.reason, "We can't place a call right now."
            )
        }
    local_date = now.astimezone(ZoneInfo(profile.timezone)).date()
    if _budget_exhausted(repo, local_date):
        return {"error": "Calls are temporarily unavailable. Please try again later."}
    attempt = repo.claim_test_slot(user_id, local_date, max_per_day=TEST_CALLS_PER_DAY)
    if attempt is None:
        return {"error": "You've used today's test calls. Try again tomorrow."}
    try:
        result = assemble(user_id, repo)
    except Exception as exc:
        logger.exception("Test briefing failed for user %d", user_id)
        repo.update_call_attempt(attempt.id, status="failed", detail=str(exc)[:200])
        return {
            "error": "I couldn't prepare your briefing just now. Please try again shortly."
        }
    attempt = repo.update_call_attempt(
        attempt.id, status="ready", briefing_id=result["briefing_id"]
    )
    if telephony is not None and _dial(repo, telephony, user, attempt, now) == "dialed":
        return {"status": "dialing", "attempt_id": attempt.id}
    return {
        "error": "We couldn't place the call right now. Please try again in a minute."
    }


def start_browser_test_call(
    user_id: int,
    repo: NewTalkRepository,
    assemble: Callable | None = None,
    now: datetime.datetime | None = None,
) -> dict:
    """Dev-only browser call (no phone involved); replaced by start_test_call in production."""
    assemble = assemble or assemble_user_briefing
    profile = repo.get_profile(user_id)
    if profile is None or not profile.consented_at:
        return {"error": "Save your profile and accept the consent first."}
    local_date = (
        (now or datetime.datetime.now(datetime.timezone.utc))
        .astimezone(ZoneInfo(profile.timezone))
        .date()
    )
    attempt = repo.claim_test_slot(user_id, local_date)
    if attempt is None:
        return {"error": "You've used today's 3 test calls. Try again tomorrow."}
    try:
        result = assemble(user_id, repo)
    except Exception as exc:
        logger.exception("Test briefing failed for user %d", user_id)
        repo.update_call_attempt(attempt.id, status="failed", detail=str(exc)[:200])
        return {
            "error": "I couldn't prepare your briefing just now. Please try again shortly."
        }
    repo.update_call_attempt(
        attempt.id, status="ready", briefing_id=result["briefing_id"]
    )
    token = issue_call_token(repo, user_id, result["briefing_id"])
    return {
        "attempt_id": attempt.id,
        "briefing_id": result["briefing_id"],
        "token": token,
        "story_count": result["story_count"],
    }


def notify_trial_ended(repo: NewTalkRepository, sms, now: datetime.datetime | None = None) -> int:
    """Send the one-off 'trial ended' SMS. Marked before sending so a failure never repeats it."""
    if sms is None:
        return 0
    now_naive = _naive_utc(now or datetime.datetime.now(datetime.timezone.utc))
    sent = 0
    for user in repo.list_trial_ended_unnotified(now_naive):
        repo.mark_trial_end_notified(user.id, now_naive)
        profile = repo.get_profile(user.id)
        name = profile.call_name if profile and profile.call_name else ""
        try:
            sms.send_notice(user.phone_e164, "trial_ended", {"name": name})
            sent += 1
        except Exception as exc:
            logger.warning("Trial-ended SMS failed for user %d: %s", user.id, type(exc).__name__)
    return sent


def tick(
    repo: NewTalkRepository,
    now: datetime.datetime | None = None,
    telephony=None,
    sms=None,
    assemble: Callable = assemble_user_briefing,
    max_assemble: int = MAX_ASSEMBLE_PER_TICK,
    calls_enabled: bool | None = None,
) -> dict:
    """One scheduler pass. Returns counters (useful for tests and logs)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    now_naive = _naive_utc(now)
    enabled = settings.CALLS_ENABLED if calls_enabled is None else calls_enabled
    stats = {
        "assembled": 0,
        "dialed": 0,
        "missed": 0,
        "retried": 0,
        "sms": 0,
        "failed": 0,
        "skipped": 0,
        "deferred": 0,
    }

    for profile in repo.list_active_profiles():
        if not profile.call_time:
            continue
        uid = profile.user_id
        user = repo.get_user(uid)
        if user is None:
            continue
        try:
            tz = ZoneInfo(profile.timezone)
            hour, minute = (int(x) for x in profile.call_time.split(":"))
        except (ValueError, KeyError):
            continue
        local_now = now.astimezone(tz)
        call_dt = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        local_date = call_dt.date()
        delta = local_now - call_dt

        # 1. assemble the briefing shortly before the call
        scheduled = repo.get_call_attempt(uid, local_date, "scheduled")
        if (
            scheduled is None
            and -PRE_ASSEMBLE <= delta <= LATE_GRACE
            and can_dial(
                user, profile, now, calls_enabled=enabled, check_window=False
            ).ok
        ):
            if stats["assembled"] >= max_assemble:
                stats["deferred"] += 1  # picked up on the next tick; nobody is dropped
                continue
            scheduled = repo.claim_call_slot(uid, local_date, "scheduled")
            if scheduled is None:
                continue
            try:
                result = assemble(uid, repo)
            except Exception as exc:
                logger.exception("Assembly failed for user %d", uid)
                repo.update_call_attempt(
                    scheduled.id, status="failed", detail=str(exc)[:200]
                )
                stats["failed"] += 1
                continue
            repo.update_call_attempt(
                scheduled.id, status="ready", briefing_id=result["briefing_id"]
            )
            stats["assembled"] += 1
            scheduled = repo.get_call_attempt(uid, local_date, "scheduled")
        if scheduled is None:
            continue

        # 2. dial at the scheduled time (and a retry that was deferred by a transient error)
        if scheduled.status == "ready" and delta >= datetime.timedelta(0):
            _dial_ready_attempt(
                repo,
                telephony,
                user,
                profile,
                scheduled,
                now,
                enabled,
                delta,
                stats,
                False,
                local_date=local_date,
            )
        retry = repo.get_call_attempt(uid, local_date, "retry")
        if retry is not None and retry.status == "ready":
            late_by = now_naive - (retry.created_at or now_naive)
            _dial_ready_attempt(
                repo,
                telephony,
                user,
                profile,
                retry,
                now,
                enabled,
                late_by,
                stats,
                True,
                local_date=local_date,
            )

        # 3. no status callback within DIAL_TIMEOUT counts as missed
        for slot in ("scheduled", "retry"):
            attempt = repo.get_call_attempt(uid, local_date, slot)
            if (
                attempt
                and attempt.status == "dialing"
                and attempt.rung_at
                and now_naive - attempt.rung_at > DIAL_TIMEOUT
            ):
                repo.update_call_attempt(
                    attempt.id, status="missed", ended_at=now_naive
                )
                stats["missed"] += 1

        # 4. one retry, RETRY_AFTER after the scheduled call was missed
        scheduled = repo.get_call_attempt(uid, local_date, "scheduled")
        ended = (scheduled.ended_at or scheduled.rung_at) if scheduled else None
        if (
            telephony is not None
            and scheduled is not None
            and scheduled.status == "missed"
            and ended is not None
            and now_naive - ended >= RETRY_AFTER
            and repo.get_call_attempt(uid, local_date, "retry") is None
            and can_dial(user, profile, now, calls_enabled=enabled).ok
        ):
            retry = repo.claim_call_slot(
                uid, local_date, "retry", scheduled.briefing_id
            )
            if retry is not None:
                repo.update_call_attempt(retry.id, status="ready")
                retry = repo.get_attempt(retry.id)
                _dial_ready_attempt(
                    repo,
                    telephony,
                    user,
                    profile,
                    retry,
                    now,
                    enabled,
                    datetime.timedelta(0),
                    stats,
                    True,
                    local_date=local_date,
                )

        # 5. both calls missed: exactly one SMS
        retry = repo.get_call_attempt(uid, local_date, "retry")
        if sms is not None and retry is not None and retry.status == "missed":
            note = repo.claim_call_slot(uid, local_date, "sms")
            if note is not None:
                try:
                    sms.send_notice(
                        user.phone_e164, "missed_call", {"name": profile.call_name}
                    )
                    repo.update_call_attempt(note.id, status="completed")
                    stats["sms"] += 1
                except Exception as exc:  # never retried: one SMS at most
                    logger.warning(
                        "Missed-call SMS failed for user %d: %s",
                        uid,
                        type(exc).__name__,
                    )
                    repo.update_call_attempt(
                        note.id, status="failed", detail=type(exc).__name__
                    )

    notify_trial_ended(repo, sms, now)
    if any(stats.values()):
        logger.info("Ring tick: %s", stats)
    return stats
