# NewzRing runbook

Each item is *symptom → check → fix*. Never paste API keys, tokens or full phone numbers into tickets or chat;
logs already mask numbers as `+91 ••••• ••XYZ`.

Quick status: `curl -s https://$DOMAIN/healthz` (`ok` / `degraded`, DB, scheduler, telephony, `calls_enabled`).
Today's calls: `curl -s https://$DOMAIN/api/admin/calls/summary -H "X-Admin-Key: $ADMIN_API_KEY"`.
Voice quality: `python scripts/call_report.py` (reads `logs/call_metrics.jsonl`).

## 1. No calls are going out
- Check `/healthz`: `scheduler` must be true, `telephony` must be `exotel`, `calls_enabled` must be true.
- `docker compose logs app | grep "Ring tick"` shows `dialed`/`skipped`/`deferred`/`failed` counters per tick.
  `skipped` with a reason in `call_attempts.detail` means `can_dial` refused (paused, trial over, outside 07:00–21:00, ...).
  `deferred` means the daily budget (`MAX_DAILY_CALL_MINUTES`) is spent.
- Exotel side: credits, KYC, the ExoPhone, voice streaming enabled, and our server IP allow-listed.
- Fix: correct the env var and `docker compose up -d`; ready attempts are dialed for up to 15 minutes after their time.

## 2. The phone rings but there is silence
- Is `wss://$DOMAIN/ws/exotel/...` reachable from the internet? `PUBLIC_BASE_URL` must be `https://`.
- Caddy proxies WebSockets by default; check `docker compose logs caddy`.
- The call token expires after 10 minutes and is single-use; a late pickup after a restart fails with close code 4401.
- Deepgram (`DEEPGRAM_API_KEY`) or TTS errors appear in the app log around the call; fix the key, no restart of Caddy needed.

## 3. Choppy audio
- Lead time between frames: `PHONE_LEAD_SECONDS` in `newtalk/config/product.py`.
- CPU saturation (`docker stats`): lower `MAX_PHONE_CALLS`.
- Network latency to Exotel; compare 16 kHz vs 8 kHz (`?sample-rate=` on the stream URL, `PHONE_SAMPLE_RATE`).

## 4. Jiya talks over the user
- `vad_hold_s` in `SessionTimings` (`newtalk/voice/timings.py`), echo from speakerphone, or a noisy line.
  Ask the user to try earphones before changing code.

## 5. Jiya stops on "hmm"
- Fillers are the `_NOISE` set in `newtalk/voice/barge_in.py`; add the missing word and its test in `test_barge_in.py`.

## 6. OTP SMS not arriving
- MSG91: DLT template status, balance, and `SMS_PROVIDER=msg91`. The app refuses to start in production with the console provider.
- Per-IP and per-phone rate limits answer HTTP 429; the user must wait out the cooldown.

## 7. LLM key rejected or exhausted
- `GROQ_API_KEY` falls back to `GROQ_API_KEY_2` automatically. Rotate the dead key in `newtalk/.env` and `docker compose up -d`.
- With no working LLM, segments fall back to a plain headline line (never cached).

## 8. Exotel outage or runaway cost
- Switch off dialing instantly: set `CALLS_ENABLED=0` in `newtalk/.env`, `docker compose up -d app`.
  The app, dashboard and OTP keep running; no new calls are placed within one tick. Users see calls as paused/unavailable.
- Re-enable with `CALLS_ENABLED=1`. Attempts that are still `ready` and younger than 15 minutes will go out.

## 9. Database backup and restore
- Nightly cron on the host: `0 3 * * * /path/to/NewsTalk/scripts/backup_db.sh /path/to/db /path/to/backups`
  (inside Docker the DB is `/data/newtalk.db` in the `newzring-data` volume; copy it out with
  `docker compose cp app:/data/newtalk.db ./newtalk.db` first, or run the script inside the container).
- Restore drill: `docker compose stop app`, copy a backup over `/data/newtalk.db`, `docker compose start app`,
  then check `/healthz` and that a test user can sign in. Do this once before launch.

## 10. Delete a user's data on request
- The user can delete their account in the app (`DELETE /api/me`). On request, do the same through the repository
  (`NewTalkRepository.delete_user`). The hashed-phone trial ledger intentionally survives deletion so a number
  cannot restart its trial.

## 11. Rotating secrets
- `SESSION_SECRET`: invalidates all login sessions and call tokens (users sign in again). Safe.
- **Never rotate `PHONE_HASH_PEPPER`** once users exist: it keys the one-trial-per-phone ledger.
- `EXOTEL_STATUS_SECRET`: change it in `.env` and restart; new calls carry the new key in their status callback.

## 12. Legacy Twilio path
- `voice/phone_call.py`, `POST /call/phone` (admin) and `voice/call_app.py` still exist for development.
  The production image excludes `twilio` and `sounddevice` (`requirements-prod.txt`), so those endpoints do not work
  there. Delivery in production is Exotel only.
