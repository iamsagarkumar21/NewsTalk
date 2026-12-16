# Running Jiya for real users

Two paths: **Docker + Caddy on a VPS** (production, section A) and the **local dev server** (sections 1-5, free tier).

## A. Production with Docker + Caddy
1. Point a DNS record for `$DOMAIN` at the VPS; open ports 80 and 443.
2. `cp newtalk/.env.example newtalk/.env` and fill it in: `APP_ENV=production`, `SMS_PROVIDER=msg91`, `ALLOW_INVITE_LOGIN=0`,
   `PUBLIC_BASE_URL=https://$DOMAIN`, `TELEPHONY_PROVIDER=exotel` and the `EXOTEL_*` values, `SESSION_SECRET`,
   `PHONE_HASH_PEPPER`, `ADMIN_API_KEY`, LLM and Deepgram keys.
3. In Exotel: allow-list the server's public IP. No applet is needed; calls are placed through the Connect API.
4. `export DOMAIN=jiya.example.com && docker compose up -d --build`
5. Check `curl https://$DOMAIN/healthz`, then follow `docs/LAUNCH_CHECKLIST.md`. Operations: `docs/RUNBOOK.md`.

The image uses `requirements-prod.txt` (no `sounddevice`, no `twilio`) and keeps the SQLite DB in the `newzring-data` volume.
Kill switch: `CALLS_ENABLED=0`.

---

# Local development

One process serves the dashboard, the API, the scheduler, the Exotel call WebSocket and the dev browser-call
WebSocket on a single port, so one HTTPS tunnel is all you need.

## 1. Configure
```bash
cp newtalk/.env.example newtalk/.env      # fill in keys; see comments in the file
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # use for SESSION_SECRET and ADMIN_API_KEY
```
Phone sign-in: set `PHONE_HASH_PEPPER` (32+ random chars, same generator) before the first user signs up and
never rotate it afterwards: it keys the one-trial-per-phone ledger, so changing it hands every number a new
trial. If it is unset the app falls back to `SESSION_SECRET`, so rotating `SESSION_SECRET` would silently
reset that enforcement too.
Phone calls: set `TELEPHONY_PROVIDER=exotel` plus the `EXOTEL_*` variables (see `newtalk/.env.example`). Without a provider the
scheduler still prepares briefings but places no calls.

## 2. Start the server
```bash
.venv/bin/python -m newtalk.scheduler.daily_job      # http://localhost:8000
```
It runs the shared pipeline at `PIPELINE_HOURS` (default 06:00, 13:00, 19:00 IST), ticks the call
scheduler every minute, dials due users, and purges text older than 30 days at 03:30.

## 3. Expose it over HTTPS (Exotel needs a public `wss://` URL; browser microphones need HTTPS too)
Cloudflare quick tunnel (free, no account):
```bash
cloudflared tunnel --url http://localhost:8000
```
or ngrok: `ngrok http 8000`. Copy the `https://...` URL into `PUBLIC_BASE_URL` in `.env` and restart.
A quick-tunnel URL changes on every restart; a named Cloudflare tunnel or reserved ngrok domain is stable.

## 4. Sign-in and invite codes (testers only)
Real users sign in with phone + OTP. For production set
`APP_ENV=production`, `SMS_PROVIDER=msg91` and `ALLOW_INVITE_LOGIN=0` (with `APP_ENV=production` the
server refuses to start unless an SMS provider with keys and `PHONE_HASH_PEPPER` are configured).

**MSG91:** set `MSG91_AUTHKEY` and `MSG91_OTP_TEMPLATE_ID`. The template must be an approved DLT OTP template
whose body contains the `##OTP##` variable (we send our own generated code). The authkey is sent in an
`authkey` HTTP header; that form was not confirmed against MSG91's official docs, so smoke-test the first
real send once.

**Reverse proxy / tunnel:** the per-IP rate limits (OTP requests, login attempts) read `CF-Connecting-IP`,
else the right-most `X-Forwarded-For` hop (Cloudflare tunnels and most proxies append the real client IP, so
earlier entries are client-controlled and ignored), else the socket peer. If the server is exposed directly
without a trusted proxy, those headers are spoofable and the limits can be bypassed.

```bash
curl -X POST localhost:8000/api/admin/invites \
  -H "X-Admin-Key: $ADMIN_API_KEY" -H "Content-Type: application/json" \
  -d '{"count": 5, "note": "demo batch"}'
```
The web app (`/app/`) signs in by phone + OTP only. Invite codes work only through `POST /api/session`
(API and test scripts, with `ALLOW_INVITE_LOGIN=1`); each code is bound to one person on first use and gives
an owner-plan account that is not subject to the trial.

## 5. First run
```bash
curl -X POST localhost:8000/pipeline/run -H "X-Admin-Key: $ADMIN_API_KEY"   # fill the news pool now
.venv/bin/python -m newtalk.ingestion.feed_health                             # which feeds are alive
```

## Backups
```bash
scripts/backup_db.sh                                   # online-safe copy into ./backups, keeps 14
(crontab -e)  0 3 * * * /full/path/to/NewsTalk/scripts/backup_db.sh
```

## Limits to know
- Free TTS (`edge-tts`) is an unofficial Microsoft endpoint: fine for a demo, replace before scaling.
- Phone (PSTN) calls are not available on free tiers; delivery is an Exotel phone call (paid) or the dev-only browser call (`ALLOW_BROWSER_CALL=1`).
- Groq free-tier rate limits are the real capacity ceiling; segments are cached per story and
  language so cost scales with stories x languages, not users.
