from __future__ import annotations

import datetime
import hmac
import json
import re
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request

from newtalk.api.security import get_repo
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

router = APIRouter()
_TERMINAL = {"completed", "failed", "skipped"}


@router.post("/telephony/exotel/status")
async def exotel_status(
    request: Request, k: str = "", repo: NewTalkRepository = Depends(get_repo)
):
    secret = settings.EXOTEL_STATUS_SECRET or ""
    if not secret or not hmac.compare_digest(k, secret):
        raise HTTPException(status_code=401, detail="invalid key")
    raw = await request.body()
    try:
        data = json.loads(raw or b"{}")
    except ValueError:  # Exotel may send application/x-www-form-urlencoded instead
        data = dict(parse_qsl(raw.decode("utf-8", "replace")))
    if not isinstance(data, dict):
        data = {}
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
    if (
        attempt.status == "completed"
        and attempt.duration_s is None
        and outcome == "completed"
        and talk > 0
    ):
        repo.update_call_attempt(
            attempt.id, duration_s=talk, ended_at=now
        )  # the stream finished first
    elif attempt.status in _TERMINAL:
        pass
    elif outcome == "completed" and talk > 0:
        repo.update_call_attempt(
            attempt.id, status="completed", duration_s=talk, ended_at=now
        )
    elif outcome in ("completed", "busy", "no-answer"):
        if attempt.status in ("dialing", "ready", "answered"):
            repo.update_call_attempt(attempt.id, status="missed", ended_at=now)
    elif outcome == "failed":
        repo.update_call_attempt(
            attempt.id, status="failed", detail="exotel failed", ended_at=now
        )
    return {"ok": True, "matched": True}
