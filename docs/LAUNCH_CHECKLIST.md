# NewzRing launch checklist

Copy this into the launch PR and tick each line with evidence (command output, screenshot, metrics).

- [ ] **1. Owner prerequisites** (spec §7) done: Exotel account + KYC + outbound ExoPhone + voice streaming enabled + our
      server IP allow-listed; MSG91 DLT templates approved for OTP, *missed call* and *trial ended*; domain + VPS with
      public HTTPS; Deepgram paid key; paid LLM key. Legal pages reviewed by counsel; landing placeholders replaced
      (domain, email, `draft` banners).
- [ ] **2. Staging:** `docker compose up -d` on the VPS; `/healthz` returns `ok`; HTTPS certificate valid; Exotel can open
      the `wss://` stream URL (run `scripts/exotel_spike.py`, Task 0, once and file the findings in
      `docs/superpowers/notes/`; confirm each "Verified fact" in the Part 4 plan, in particular whether closing the
      WebSocket hangs up the call).
- [ ] **3. Real-call acceptance** on the owner's phone, English **and** Hinglish, on mobile data, with speaker and earphones:
  - [ ] pickup → first audio ≤ 2 s
  - [ ] "hmm" never interrupts
  - [ ] "ruko" / "next" / "dobara" work
  - [ ] a question is answered in ≤ 2 sentences
  - [ ] barge-in stops speech ≤ 400 ms after the first real word (p95 from `python scripts/call_report.py`)
  - [ ] pressing 9 pauses the account and no call comes the next day
  - [ ] the call ends by 5:00
  - [ ] missed call → one retry after 10 minutes → exactly one SMS
- [ ] **4. Five-phone concurrency test** (team phones, same minute): all ring, no cross-talk, p95 metrics within targets,
      CPU < 70 % (`docker stats`).
- [ ] **5. Soak:** one scheduled call per day for 3 days on the owner's number; memory flat, no leaked tasks, logs contain
      no unmasked numbers (`docker compose logs app | grep -E '\+91[0-9]{10}'` prints nothing), backup restore drill done.
- [ ] **6. Cost check:** telephony price × minutes + LLM + SMS per trial user ≤ ₹40; `MAX_DAILY_CALL_MINUTES` set to an
      affordable number.
- [ ] **7. Rollback plan:** `CALLS_ENABLED=0` (instant, within one tick), previous image tag, DB backup path written down.
- [ ] **8. Soft launch** to ≤ 20 invited users for one week before any marketing; review `scripts/call_report.py` daily.
