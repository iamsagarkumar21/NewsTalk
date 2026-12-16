# Exotel spike findings (Part 4, Task 0)

**Status: NOT RUN YET.** Fill this in after running `scripts/exotel_spike.py` against the owner's own phone
(see the script's docstring). Copy only answers here, never raw output (it can contain phone numbers).

Run 1: pickup, speak ~10 s, hang up. Run 2: `--close-after 20`, do not hang up.

| # | Question | Answer (value / yes / no) | Plan assumption | If different, change |
|---|---|---|---|---|
| a | Exact `start.media_format` (encoding, sample_rate, bit_rate) | TBD | PCM s16le, 16 kHz with `?sample-rate=16000` | `PHONE_SAMPLE_RATE`, `exotel_call.py` |
| b | Does `?sample-rate=16000` on the stream URL really give 16 kHz? | TBD | yes | `ExotelProvider.stream_url` |
| c | Does `probe=hello` reach `start.custom_parameters` / the WS query? | TBD | may be stripped (token is in the URL path) | nothing (token already in path) |
| d | Frame size and cadence (bytes, median gap) | TBD | ~100 ms, 3 200 bytes at 16 kHz | `ExotelLine.send_frame`, pacing |
| e | Is `mark` echoed, and how long after it was sent? | TBD | echoed when earlier audio has played | `PhoneTransport.on_mark` |
| f | After `clear`, how much queued audio still plays? | TBD | none | barge-in latency budget |
| g | **Does closing the WebSocket from our side hang up the call?** | TBD | yes | if no: add `hangup(call_sid)` to `ExotelProvider` (termination API) and call it from `ExotelLine.hangup` |
| h | Status-callback payload: JSON or form, field names, delay | TBD | JSON: `CallSid`, `Status`, `ConversationDuration`, `CustomField` | `telephony/status.py` |
| i | Seconds from dial request to the first `start` event (pickup → first audio) | TBD | ≤ 2 s after pickup | `can_dial`/timeouts (`DIAL_TIMEOUT`) |
| j | Concurrency limit and per-minute price (dashboard / Exotel support) | TBD | unknown | `MAX_PHONE_CALLS`, `MAX_DAILY_CALL_MINUTES` |
