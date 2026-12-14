# NewzRing — Production Design (India-first)

Status: design approved in chat 2026-12-08; written spec awaiting owner review.
Brand: **NewzRing** ("News that calls you."). Assistant persona: **Jiya** (unchanged).

## 1. What we are building

A personalised daily news briefing that **phones the user**. The user lands on a marketing page,
signs in with their mobile number (SMS OTP), picks interests and a call time, and gets a
free 5-day trial: every day at that time our server dials their phone and Jiya reads a
tight, sourced briefing of **at most 5 minutes**. The user can interrupt, ask follow-ups, say
"ruko / next / dobara" and the backend handles barge-in, fillers and silence. No app, no Telegram,
no browser needed once signed up.

### Success criteria
- A stranger can go landing page → OTP → onboarding → "call me now" test call in < 3 minutes.
- Daily call starts within 60 s of the chosen time; first audio < 2 s after pickup.
- Barge-in: Jiya is silent within 400 ms of the first interim transcript containing a real word (and within ~0.9 s of word-less speech-like noise); "hmm/haan/ok" does **not** cut her off.
- A call never exceeds 300 s; the wrap-up is triggered at 270 s (the closing line plays right after the current chunk) and the line is hung up at 300 s regardless.
- A number is dialed only if: OTP-verified + consent recorded + inside trial/paid + not paused + inside call window.
- Trial cost per user stays below ₹40 (5 calls × ≤5 min telephony + LLM, segments shared across users).

### Non-goals (this release)
- Payments / paid plans (we only show "trial ended — join waitlist").
- Non-Indian numbers, WhatsApp delivery, native apps, languages beyond en/hinglish/hi.
- Moving off SQLite (documented as a post-launch step; code stays repository-based).

## 2. Audience (drives copy and defaults)

1. **Metro commuter, 25–38** (Delhi/Mumbai/Bengaluru/Hyderabad): 45–90 min commute, earphones in,
   overwhelmed by feeds. Wants markets + tech + city + cricket, hands-free. Hinglish-native.
2. **Busy founder / investor / analyst**: wants a 5-minute 7 a.m. catch-up instead of 20 minutes over six apps.
3. **Secondary:** parents/seniors who prefer a phone call to an app (family sign-up is a later idea).

Product promises (each must be literally true): *only your topics*, *5 minutes max*, *you can talk back*,
*no app, no card*, *sources named, uncertainty flagged*.

## 3. User journey

```
Landing (/) ──CTA phone──▶ /app/ login ──SMS OTP──▶ Onboarding (name, topics, time, language, consent)
   ──▶ Home (trial banner, next call, edit, pause) ──▶ "Call me now" (test) ──▶ daily PSTN call
   ──▶ day 5 ends: SMS "trial over" + waitlist, calls stop
```
Trial starts when consent is first recorded (not at sign-up). One trial per phone number, enforced by
a salted-hash `trial_ledger` that survives account deletion (disclosed in the privacy policy).

## 4. Architecture

```
            ┌──────────── FastAPI process (single, port 8000) ────────────┐
Browser ──▶ │ /            landing (static)                                │
            │ /app/        dashboard SPA (phone login, onboarding, home)   │
            │ /api/*       auth(OTP), me, topics, calls, admin             │
            │ /ws/exotel/* Exotel media stream ◀──────────────┐            │
            │ /telephony/exotel/status  call status webhook ◀─┤            │
            │ scheduler: pipeline 3×/day, ring tick 60 s      │            │
            └──────┬───────────────────────────────┬──────────┼────────────┘
                   │ SQLite (repository)           │ Deepgram  │ Exotel (PSTN)
                   ▼                               ▼ STT       ▼
          users/profiles/segments/attempts     edge-tts / Aura TTS → PCM → phone line
```
Unchanged: ingestion → clustering → scoring → context → **segments cached per (story, language)** →
per-user assembly. LLM cost scales with stories × languages, never with users.

### Telephony facts (verified against Exotel docs on 2026-12-08)
Sources: <https://developer.exotel.com/docs/agentstream/websocket-protocol>,
<https://developer.exotel.com/docs/agentstream/stream-voicebot-applet>,
<https://developer.exotel.com/docs/agentstream/connect-voice-ai>,
<https://developer.exotel.com/docs/voice-v1/api-reference/status-callback>,
<https://developer.exotel.com/docs/faqs/trai-regulations>.
- Outbound: `POST https://api.in.exotel.com/v1/Accounts/{SID}/Calls/connect`, HTTP Basic (API key : token),
  form fields `From` (number to dial, E.164), `CallerId` (our ExoPhone), `StreamUrl` (wss, ≤600 chars),
  `StreamType=bidirectional`, optional `StatusCallback`, `StatusCallbackEvents[]=terminal`, `TimeLimit`, `CustomField` (≤128 chars).
- Media: **raw PCM s16le mono, base64 in JSON — not μ-law.** Default 8 kHz; `?sample-rate=16000` on the
  stream URL selects 16 kHz. Chunks must be 3 200–100 000 bytes and a multiple of 320.
- Events from Exotel: `connected`, `start` (has `call_sid`, `media_format.sample_rate`), `media`, `dtmf`, `mark`, `stop`
  (`reason`: `stopped` | `callended`). To Exotel: `media`, `mark`, **`clear`** (drops audio not yet played — used for barge-in).
  A `mark` is echoed back when the audio sent before it has finished playing.
- URL query params on the stream URL may be stripped on outbound calls ⇒ **put the per-call token in the URL path**
  (`/ws/exotel/{token}`) and also pass `CustomField`.
- WebSocket auth is IP allow-listing (ask Exotel) or Basic credentials in the URL; we use the signed single-use path token
  plus the allow-list.
- Status callback (JSON when `StatusCallbackContentType=application/json`): `CallSid`, `Status`
  (`completed|failed|busy|no-answer`), `ConversationDuration`, `CustomField`. Delivery can fail ⇒ fall back to Call Details API.
- Not found in docs (must be confirmed with Exotel sales/support): concurrency limits, per-minute price, whether
  voice streaming is enabled on a new account (it must be requested).

### Compliance (not legal advice — owner must confirm with counsel before launch)
- Daily briefings requested by the user are a **service/transactional** call, not promotional; Exotel documents
  promotional calls as DND-filtered and 9 a.m.–9 p.m. only. We conservatively keep a **07:00–21:00 local call window**,
  scrub DND ourselves, keep timestamped consent records, honour opt-out immediately (the legal ceiling is 7 days),
  and offer "press 9 to stop calls" on every call plus pause/delete in the dashboard.
- OTP and notice SMS need DLT registration (entity, sender ID, templates). DLT is **not** required for voice.
- Recording: we store **text only**, never audio (already the case).

## 5. Data model changes (Part 1)

`users` += `phone_e164` (unique, nullable for legacy), `phone_verified_at`, `plan` (`trial|owner|paid`),
`trial_started_at`, `trial_ends_at`. New tables: `otp_challenges`, `trial_ledger`. Later parts add
`call_attempts.provider_call_id` and `call_metrics` (Parts 3–4). `NotificationChannel.phone_*` become unused.

## 6. Delivery in four self-contained parts

| Part | Deliverable | Needs Exotel? | Depends on |
|---|---|---|---|
| 1 | Phone OTP auth, trial/entitlement, onboarding API + new dashboard | No | — |
| 2 | Landing page, brand, legal pages, SEO, sample audio | No | Part 1 only for the CTA target URL |
| 3 | Telephony voice engine: backend barge-in / fillers / silence / 5-min cap / metrics, with a simulated phone line | No | — |
| 4 | Exotel integration, scheduler switch (Telegram removed), SMS fallback, opt-out, cost guard, deployment, launch checklist | **Yes** | 1, 3 |

Parts 1, 2, 3 can be built in any order or in parallel sessions (different files). Part 4 last.
Each plan file starts with a "Session kickoff prompt" so a fresh session needs nothing else.

## 7. Owner prerequisites (start now — they have multi-day lead times)
1. **MSG91** account + DLT entity registration + approved OTP template (and later "missed call" and "trial ended" templates).
2. **Exotel** account, KYC, an ExoPhone for outbound, **voice streaming enabled** (support request), IP allow-list for our server.
3. A **domain** + VPS with public HTTPS; trademark search for "NewzRing" (IP India classes 9/38/41; NEWZING exists nearby).
4. **Deepgram** paid-tier key (free credit won't sustain call volume) and a **paid LLM key** (Groq free tier cannot serve launch load).
5. Counsel review of privacy policy, terms, consent wording and TRAI classification.

## 8. Risks
| Risk | Mitigation |
|---|---|
| Exotel stream details differ from docs (media_format, params stripped) | Part 3 builds against a `PhoneLine` interface + simulator; Part 4 starts with a one-call spike |
| STT mishears on phone audio (Hinglish) | Request 16 kHz stream; Deepgram nova-3 `multi`; metrics on transcripts |
| Echo / speakerphone leaks Jiya into STT | Text echo guard (exists) + backchannel-aware barge-in |
| LLM/TTS free-tier outages at call time | Pre-assemble at T−10; cached segments; TTS fallback chain; apologise + retry once |
| Runaway cost | Hard 300 s cap, per-day minute budget, global kill switch, one retry only |
| OTP SMS abuse (pumping) | per-phone + per-IP limits, India-only numbers, cooldown, attempts cap |
