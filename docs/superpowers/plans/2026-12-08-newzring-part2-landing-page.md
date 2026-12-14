# NewzRing Part 2 — Landing Page, Brand and Legal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Session kickoff prompt (paste this into a fresh session)

> Read `docs/superpowers/specs/2026-12-08-newzring-production-design.md` and then
> `docs/superpowers/plans/2026-12-08-newzring-part2-landing-page.md`. Before writing any markup, invoke the
> `frontend-design:frontend-design` skill and apply it to every visual task. Execute the plan task by task, commit after each task,
> and verify visually in the browser pane at 375 px, 768 px and 1280 px, light and dark. Stop at "Definition of done".

**Goal:** A fast, no-build, no-third-party landing page at `/` that makes a first-time Indian visitor understand "a phone call with
only your news, 5 minutes, free for 5 days" within 5 seconds — and lets them hear it, feel it, and start sign-up.

**Architecture:** Static HTML/CSS/JS in `newtalk/landing/`, served by FastAPI at `/` (mounted **last** so API routes win), with its own
CSP/cache headers separate from the dashboard. Interactive demos use pre-rendered audio and a JSON copy/sample file — no runtime LLM/TTS
calls, so the page costs nothing to run and cannot be abused. The CTA hands the typed phone number to `/app/#/login?phone=…` (Part 1).

**Tech Stack:** HTML5, modern CSS (custom properties, `clamp()`, `prefers-color-scheme`, `prefers-reduced-motion`), vanilla ES modules
(< 30 KB), `edge-tts` (build-time only, to generate sample audio), pytest for static checks, Node ≥ 22 (already installed) for pure-JS unit tests,
Chrome DevTools/Playwright MCP for visual QA.

**Spec:** `docs/superpowers/specs/2026-12-08-newzring-production-design.md` (sections 1–3).

## Global Constraints
- Brand: **NewzRing**; tagline **"News that calls you."**; assistant **Jiya**. Never claim what we do not do (see Truth table).
- Zero third-party requests at runtime: no CDN scripts, fonts, analytics or embeds. Self-host any font as WOFF2 (OFL/Apache only) or use the system stack.
- First load (HTML+CSS+JS+JSON+favicon) ≤ 120 KB, everything above the fold ≤ 250 KB; audio loads only on a user gesture.
- Lighthouse mobile (4G profile): Performance ≥ 90, Accessibility ≥ 95, Best Practices ≥ 95, SEO ≥ 95; LCP < 2.0 s, CLS < 0.05.
- Readable without JS; keyboard operable; visible focus; contrast ≥ 4.5:1; respects `prefers-reduced-motion` (no ringing animation, no auto-scroll).
- Works at 320 px width with no horizontal scroll; tap targets ≥ 44 px.
- Languages: English default + Hinglish toggle persisted in `localStorage` (wrapped in try/catch). Hindi (Devanagari) UI is out of scope for the landing page.
- No fabricated social proof (no fake user counts, logos, testimonials). Use honest early-access language until real numbers exist.
- Tests: pytest, no network, never the real `newtalk.db`.

## Truth table (copy may say only what is true)
| Claim | True because |
|---|---|
| "5 minutes max" | Part 3 enforces a 300 s hard cap |
| "Free for 5 days, no card" | Part 1 trial; no payment collected |
| "Only your topics" | per-user selection (`composer/user_selection.py`) |
| "Talk back / interrupt" | Part 3 barge-in + Q&A |
| "Hindi, Hinglish, English" | three supported call languages |
| "Calls your phone — no app" | Part 4 |
| "Sources named, uncertainty flagged" | rules in `composer/segments.py` (`SENSITIVE_RULES`) |
| "N+ sources" | compute `len(RSS_FEEDS)` from `newtalk/ingestion/sources_config.py` at build time and round down to a multiple of 10; if unsure write "dozens of" |
| Anything about pricing after day 5 | **Not decided** — only say "We'll tell you before anything changes. No card needed to try." |

## Review Focus
- JS disabled or slow network: hero, copy, FAQ and CTA still make sense; the CTA form degrades to a plain GET to `/app/`.
- Autoplay blocked / `Audio.play()` rejected: the Answer button shows a gentle retry hint, never a console error loop.
- Visitor types a non-Indian or malformed number: inline friendly message; no navigation; the number is never sent anywhere but the `/app/` URL fragment.
- Reduced motion + dark mode + 320 px + 200 % zoom: nothing overlaps or is clipped.
- Hinglish toggle: every `data-i18n` element flips; no layout break from longer strings; `<html lang>` updates.
- `/` must not shadow `/health`, `/api/*`, `/ws/*`, `/app/*`, `/pipeline/*`, `/call/*`, `/briefing/*`, `/telephony/*`, `/docs`.

## File Structure
| File | Responsibility |
|---|---|
| `newtalk/landing/index.html` | Semantic page, all sections, JSON-LD, meta/OG |
| `newtalk/landing/styles.css` | Design tokens, layout, components, dark mode, motion |
| `newtalk/landing/landing.js` | Answer demo, topic chips, interrupt demo, i18n toggle, CTA; exports pure helpers |
| `newtalk/landing/copy.json` | EN + Hinglish strings keyed by `data-i18n` |
| `newtalk/landing/samples.json` | Sentence timings + per-topic sample lines (generated) |
| `newtalk/landing/audio/*.mp3` | Pre-rendered samples (generated, committed, ≤ 1 MB total) |
| `newtalk/landing/{privacy,terms}.html`, `robots.txt`, `sitemap.xml`, `og.png`, `favicon.svg` | Legal + SEO assets |
| `scripts/make_landing_samples.py` | Build-time audio + timing generator (edge-tts) |
| `newtalk/scheduler/daily_job.py` | Mount landing at `/`, landing-specific headers |
| `newtalk/tests/unit/test_landing_static.py`, `test_landing_routes.py`, `test_landing_js.py` | Tests |

---

## Design brief (input to the frontend-design skill)

**Audience:** (1) metro commuter 25–38, earphones in, Hinglish-native, wants markets/tech/cricket/city, hates feeds;
(2) busy founder/investor wanting a crisp 7 a.m. catch-up. Assume ~70 % of visits are on a phone, arriving from Instagram/WhatsApp/LinkedIn shares.

**Feeling:** trustworthy, warm, quick, a little witty — closer to Zerodha/CRED/Notion than a news portal. Calm confidence, generous
whitespace, one bold accent, no stock-photo people, no newsprint clichés. The *phone call* is the hero object.

**Concept — "The page that rings":** the hero is a lock-screen style incoming call ("NewzRing · Jiya") that gently pulses. Tapping
**Answer** plays a real ~20-second sample while captions appear sentence-by-sentence in sync with the audio and topic tags light up
(Markets, Cricket…). Nothing is described that the visitor can't immediately hear.

**Three signature interactions (each explainable in one line):**
1. **Answer the call** (hero) — hear Jiya, see live captions.
2. **Pick your world** — tap topic chips; the caption card swaps to what Jiya would say for that topic and a ▶ plays a 6–8 s clip. Personalisation understood in one tap.
3. **Interrupt me** — scripted mini-conversation ("ruko, ye FII kya hota hai?" → two-line answer → "ok, aage bolo" → she resumes) that animates on scroll-into-view with a Replay button. Shows barge-in + Q&A without audio.

**Page structure (order matters):**
1. Sticky slim header: logo, EN/Hinglish toggle, "Start free" button.
2. **Hero** — H1, sub, ringing phone card (Answer), phone-number CTA form, trust microcopy.
3. **Proof strip** — `5 min a day` · `Only your topics` · `Talk back anytime` · `Hindi · Hinglish · English`.
4. **Pick your world** (interaction 2). 5. **Interrupt me** (interaction 3).
6. **How it works** — 3 steps: number → topics & time → pick up.
7. **Who it's for** — "Your commute", "Before the market opens", "Between meetings".
8. **Trust & control** — number only used to call you; press 9 / pause anytime; sources named; delete data in one tap.
9. **Free for 5 days** — honest line from the Truth table. 10. **FAQ** (`<details>`). 11. **Final CTA** + footer (Privacy, Terms, contact email constant).

## Copy deck (use exactly; Hinglish is Roman script on the landing page)

| Key | English | Hinglish |
|---|---|---|
| `hero.h1` | News that calls you. | Khabar ab aapko call karegi. |
| `hero.sub` | Pick what you care about. Every day at your time, Jiya rings your phone with a crisp 5-minute briefing — and you can talk back. | Jo aapko chahiye wahi chuno. Roz aapke time par Jiya call karke 5 minute ki crisp briefing sunayegi — aur aap beech me bol bhi sakte ho. |
| `hero.cta` | Start free for 5 days | 5 din free try karo |
| `hero.micro` | No app. No card. Just your phone number. | Koi app nahi. Koi card nahi. Bas aapka phone number. |
| `hero.answer` | Answer | Uthao |
| `hero.hint` | Tap to hear a real sample | Sample sunne ke liye tap karo |
| `hero.sample` | Sample briefing — illustrative | Sample briefing — sirf example |
| `proof.1` | 5 minutes a day, max | Roz max 5 minute |
| `proof.2` | Only your topics | Sirf aapke topics |
| `proof.3` | Talk back anytime | Beech me kabhi bhi bolo |
| `proof.4` | Hindi · Hinglish · English | Hindi · Hinglish · English |
| `world.h2` | Pick your world. Jiya does the rest. | Apni duniya chuno. Baaki Jiya sambhal legi. |
| `interrupt.h2` | Interrupt her. She doesn't mind. | Beech me roko. Jiya bura nahi manti. |
| `interrupt.user1` | ruko, ye FII kya hota hai? | ruko, ye FII kya hota hai? |
| `interrupt.jiya1` | FII means foreign institutional investors — big overseas funds. When they sell, markets usually dip. | FII matlab foreign institutional investors — videshi bade funds. Jab ye bechte hain, market aam taur par gir jata hai. |
| `interrupt.user2` | ok, aage bolo | ok, aage bolo |
| `interrupt.jiya2` | Back to it — Nifty closed 187 points lower… | Wapas aate hain — Nifty 187 points neeche band hua… |
| `how.h2` | Three taps to your first call | Teen step me pehla call |
| `how.1` | Enter your number | Number daalo |
| `how.2` | Pick topics and a time | Topics aur time chuno |
| `how.3` | Pick up. That's it. | Phone uthao. Bas. |
| `who.1` | Your commute | Aapka commute |
| `who.2` | Before the market opens | Market khulne se pehle |
| `who.3` | Between meetings | Meetings ke beech |
| `trust.1` | Your number is only used to call you. | Aapka number sirf call karne ke liye hai. |
| `trust.2` | Pause or stop any time — or press 9 on a call. | Kabhi bhi pause ya band karo — ya call par 9 dabao. |
| `trust.3` | Sources named, uncertainty flagged. | Source ka naam, aur jahan pakka nahi wahan saaf bata denge. |
| `trust.4` | Delete your data in one tap. | Ek tap me apna data delete karo. |
| `free.h2` | Free for 5 days. No card. | 5 din free. Card nahi. |
| `free.body` | Try the full thing. We'll tell you before anything changes. | Poora try karo. Kuch badalne se pehle hum bata denge. |
| `cta.final` | Your first call is a minute away. | Pehla call bas ek minute door hai. |
| `phone.error` | Enter a 10-digit Indian mobile number | 10 digit ka Indian mobile number daalo |

**FAQ (EN; write a Hinglish mirror under `faq.N.q` / `faq.N.a` keys):**
1. *Is it really free?* — Yes: 5 days, no card. We'll tell you before anything changes.
2. *Will I get spam calls?* — No. One call a day, at the time you pick, between 7 am and 9 pm. Pause or stop any time, or press 9 on a call.
3. *Which numbers work?* — Indian mobile numbers for now.
4. *What if I miss the call?* — We try once more after about 10 minutes, then send a text.
5. *Can I interrupt?* — Yes. Say "ruko", "next" or ask a question; Jiya answers and carries on.
6. *Where does the news come from?* — {N}+ news sources across India and the world; Jiya names them and tells you when something is unconfirmed.
7. *Is my number safe?* — We use it only to call you and verify your login. We never sell it. You can delete it any time.
8. *Do you record my calls?* — No audio is stored. We keep a text transcript for 30 days so you can read it in the app.

---

### Task 1: Serve the landing page at `/` without shadowing anything

**Files:**
- Create: `newtalk/landing/index.html` (stub), `newtalk/landing/styles.css` (stub comment), `newtalk/landing/robots.txt`
- Modify: `newtalk/scheduler/daily_job.py`
- Test: `newtalk/tests/unit/test_landing_routes.py`

**Interfaces:** Produces `LANDING_DIR = Path(__file__).resolve().parent.parent / "landing"`; `GET /` → landing `index.html` (200, no redirect); `/app/` unchanged; landing responses get their own CSP and `Cache-Control` (`public, max-age=300` for HTML/JSON/XML/TXT, `public, max-age=86400, immutable` for `/audio/*`, `*.css`, `*.js`).

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_landing_routes.py
import pytest
from fastapi.testclient import TestClient

from newtalk.scheduler import daily_job


@pytest.fixture
def client():
    return TestClient(daily_job.app)


def test_root_serves_landing_not_redirect(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and "NewzRing" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_existing_routes_are_not_shadowed(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/app/").status_code == 200
    assert client.get("/api/topics").status_code == 200
    assert client.post("/pipeline/run").status_code in (401, 503)  # admin guard, not a 404 from the landing mount


def test_static_assets_robots_and_cache(client):
    assert client.get("/robots.txt").status_code == 200
    css = client.get("/styles.css")
    assert css.status_code == 200 and "immutable" in css.headers.get("cache-control", "")
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_landing_routes.py -q` → FAIL (`/` redirects to `/app/`).
- [ ] **Step 3: Implement** — in `daily_job.py`: define `LANDING_DIR`; delete the `root()` redirect route; **after** the `/app` mount add `app.mount("/", StaticFiles(directory=LANDING_DIR, html=True), name="landing")` (it must be the last mount). Extend `security_headers`: for paths **not** starting with `/app`, `/api`, `/ws`, `/health`, `/pipeline`, `/call`, `/briefing`, `/telephony`, `/docs`, `/openapi.json` set
  `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`
  and the cache headers above (only if the response has no `Cache-Control` already). Stubs: `index.html` = `<!doctype html><title>NewzRing</title>`, `styles.css` = `/* NewzRing landing */`, `robots.txt` = `User-agent: *\nAllow: /\nSitemap: /sitemap.xml\n`.
- [ ] **Step 4: Run to verify it passes** — same command → PASS; then the full unit suite (`.venv/bin/python -m pytest newtalk/tests/unit -q`).
- [ ] **Step 5: Commit** — `git add newtalk/landing newtalk/scheduler/daily_job.py newtalk/tests/unit/test_landing_routes.py && git commit -m "feat(landing): serve static landing at / with its own CSP and cache headers"`

---

### Task 2: Sample audio and caption timings

**Files:**
- Create: `scripts/make_landing_samples.py`, `newtalk/landing/audio/*.mp3`, `newtalk/landing/samples.json`
- Test: `newtalk/tests/unit/test_landing_static.py` (assets part)

**Interfaces:** Produces `samples.json` of the shape
`{"hero": {"en": {"audio": "audio/hero-en.mp3", "sentences": [{"t": 0.0, "text": "…", "tags": ["Markets"]}]}, "hinglish": {...}}, "topics": {"<slug>": {"label": {"en": "…", "hinglish": "…"}, "line": {"en": "…", "hinglish": "…"}, "audio": {"en": "audio/topic-<slug>-en.mp3", "hinglish": "audio/topic-<slug>-hinglish.mp3"}}}}`.
Slugs are those of `newtalk/config/interests.py`: `tech, markets, economy, politics, geopolitics, science, health, sports, entertainment`.
Voices: `en-IN-NeerjaNeural` (en) and `hi-IN-SwaraNeural` (hinglish, **mixed script** — Hindi words in Devanagari, English in Latin — because that is what the hi-IN voice reads correctly; see `LANGUAGE_STYLE["hinglish"]` in `newtalk/composer/segments.py`). Captions show the same text as the audio. Samples are illustrative (generic Sensex/Nifty/RBI/"the Indian team" and round numbers only) and the page labels them "Sample briefing — illustrative".

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_landing_static.py
import json
import re
from pathlib import Path

LANDING = Path(__file__).resolve().parents[2] / "landing"
SLUGS = {"tech", "markets", "economy", "politics", "geopolitics", "science", "health", "sports", "entertainment"}


def test_samples_json_matches_assets_and_topics():
    data = json.loads((LANDING / "samples.json").read_text())
    assert set(data["topics"]) == SLUGS
    for lang in ("en", "hinglish"):
        sentences = data["hero"][lang]["sentences"]
        assert (LANDING / data["hero"][lang]["audio"]).exists()
        assert len(sentences) >= 3
        assert [s["t"] for s in sentences] == sorted(s["t"] for s in sentences)
    for topic in data["topics"].values():
        for lang in ("en", "hinglish"):
            assert (LANDING / topic["audio"][lang]).exists() and topic["line"][lang].strip()


def test_audio_budget():
    total = sum(p.stat().st_size for p in (LANDING / "audio").glob("*.mp3"))
    assert total <= 1_000_000, f"{total} bytes of audio"
```

- [ ] **Step 2: Run to verify it fails** — missing `samples.json` → FAIL.
- [ ] **Step 3: Create `scripts/make_landing_samples.py`** (complete content, run once with network):

```python
"""Build-time only: renders landing sample audio with edge-tts and records sentence timings."""
import asyncio
import json
from pathlib import Path

import edge_tts

OUT = Path(__file__).resolve().parent.parent / "newtalk" / "landing"
VOICES = {"en": "en-IN-NeerjaNeural", "hinglish": "hi-IN-SwaraNeural"}

HERO = {
    "en": [
        ("Good morning Asha. Here's your five minutes.", []),
        ("Sensex slipped about two hundred points as foreign investors sold IT stocks.", ["Markets"]),
        ("In cricket, India won the first T20 by six wickets.", ["Cricket"]),
        ("And a new AI rule is out: companies must now label AI-made content.", ["Tech"]),
    ],
    "hinglish": [
        ("Good morning Asha। ये रहे आपके पाँच minute।", []),
        ("आज Sensex करीब दो सौ points गिरा, क्योंकि foreign investors ने IT stocks बेचे।", ["Markets"]),
        ("Cricket में India ने पहला T20 छह wickets से जीता।", ["Cricket"]),
        ("और AI पर एक नया नियम आया है: अब companies को AI से बने content पर label लगाना होगा।", ["Tech"]),
    ],
}

TOPICS = {
    "tech": ({"en": "Tech", "hinglish": "Tech"},
             {"en": "A new AI model can now draft code reviews in seconds, and developers are testing it this week.",
              "hinglish": "एक नया AI model अब seconds में code review लिख सकता है, और developers इस हफ्ते इसे test कर रहे हैं।"}),
    "markets": ({"en": "Markets", "hinglish": "Market"},
                {"en": "Nifty ended near its day's high, led by banks, while IT stocks stayed under pressure.",
                 "hinglish": "Nifty दिन के high के पास बंद हुआ, banks ने साथ दिया, लेकिन IT stocks पर दबाव रहा।"}),
    "economy": ({"en": "Economy", "hinglish": "Economy"},
                {"en": "Retail inflation eased a little last month, which could give the RBI more room on rates.",
                 "hinglish": "पिछले महीने retail inflation थोड़ी कम हुई, जिससे RBI को rates पर थोड़ी और गुंजाइश मिल सकती है।"}),
    "politics": ({"en": "Politics", "hinglish": "Politics"},
                 {"en": "Parliament's session opens with a new bill on digital privacy at the top of the agenda.",
                  "hinglish": "Parliament का session शुरू हुआ, और digital privacy पर एक नया bill agenda में सबसे ऊपर है।"}),
    "geopolitics": ({"en": "World", "hinglish": "Duniya"},
                    {"en": "India and the EU restarted trade talks, with tariffs on cars and steel the main sticking points.",
                     "hinglish": "India और EU ने trade talks फिर शुरू किए, और cars व steel पर tariffs मुख्य मुद्दे हैं।"}),
    "science": ({"en": "Science", "hinglish": "Science"},
                {"en": "A space mission has sent back its first clear images of a distant asteroid.",
                 "hinglish": "एक space mission ने एक दूर के asteroid की पहली साफ़ images भेजी हैं।"}),
    "health": ({"en": "Health", "hinglish": "Health"},
               {"en": "Doctors are urging early flu shots this season as cases start rising in several cities.",
                "hinglish": "कई शहरों में cases बढ़ने लगे हैं, इसलिए doctors इस season में flu shot जल्दी लगवाने को कह रहे हैं।"}),
    "sports": ({"en": "Sports", "hinglish": "Khel"},
               {"en": "India's openers put on a hundred-run stand to set up a comfortable chase in the second T20.",
                "hinglish": "दूसरे T20 में India के openers ने सौ runs की partnership की और chase आसान कर दिया।"}),
    "entertainment": ({"en": "Bollywood", "hinglish": "Bollywood"},
                      {"en": "A much-awaited Hindi film dropped its trailer today and fans are already talking about the music.",
                       "hinglish": "एक बहुप्रतीक्षित Hindi film का trailer आज आया और fans music की बातें कर रहे हैं।"}),
}


async def render(text: str, voice: str, path: Path) -> list[dict]:
    comm = edge_tts.Communicate(text, voice)
    boundaries: list[dict] = []
    audio = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
        elif chunk["type"] in ("SentenceBoundary", "WordBoundary"):
            boundaries.append({"t": chunk["offset"] / 10_000_000, "text": chunk["text"], "kind": chunk["type"]})
    path.write_bytes(bytes(audio))
    return boundaries


def to_sentences(boundaries: list[dict], lines: list[tuple[str, list[str]]]) -> list[dict]:
    """Prefer real SentenceBoundary events; otherwise start each line at its first word."""
    sentences = [b for b in boundaries if b["kind"] == "SentenceBoundary"]
    if len(sentences) == len(lines):
        return [{"t": round(s["t"], 2), "text": text, "tags": tags} for s, (text, tags) in zip(sentences, lines)]
    words = [b for b in boundaries if b["kind"] == "WordBoundary"]
    out, cursor = [], 0
    for text, tags in lines:
        out.append({"t": round(words[min(cursor, len(words) - 1)]["t"], 2), "text": text, "tags": tags})
        cursor += len(text.split())
    return out


async def main() -> None:
    (OUT / "audio").mkdir(parents=True, exist_ok=True)
    result: dict = {"hero": {}, "topics": {}}
    for lang, lines in HERO.items():
        boundaries = await render(" ".join(t for t, _ in lines), VOICES[lang], OUT / "audio" / f"hero-{lang}.mp3")
        result["hero"][lang] = {"audio": f"audio/hero-{lang}.mp3", "sentences": to_sentences(boundaries, lines)}
    for slug, (label, line) in TOPICS.items():
        entry = {"label": label, "line": line, "audio": {}}
        for lang in VOICES:
            await render(line[lang], VOICES[lang], OUT / "audio" / f"topic-{slug}-{lang}.mp3")
            entry["audio"][lang] = f"audio/topic-{slug}-{lang}.mp3"
        result["topics"][slug] = entry
    (OUT / "samples.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
```

  Run: `.venv/bin/python scripts/make_landing_samples.py` (needs internet). Open each generated mp3 once and listen; if a clip mispronounces a word, adjust that line in the script and re-run. If total audio exceeds 1 MB, shorten the hero lines (not the topic clips).
- [ ] **Step 4: Run to verify it passes** — `.venv/bin/python -m pytest newtalk/tests/unit/test_landing_static.py -q` → PASS.
- [ ] **Step 5: Commit** — `git add scripts/make_landing_samples.py newtalk/landing/audio newtalk/landing/samples.json newtalk/tests/unit/test_landing_static.py && git commit -m "feat(landing): pre-rendered sample audio and caption timings"`

---

### Task 3: Design system, page skeleton and hero (static first)

**Files:** Overwrite `newtalk/landing/index.html`, `styles.css`; create `favicon.svg`, `og.png`; extend `test_landing_static.py`.

**Interfaces:** Produces section ids used by Task 4: `#hero`, `#answer` (button), `#caption` (live region), `#cta-form` (`<form action="/app/" method="get">` with `#phone` input named `phone`), `#proof`, `#world`, `#interrupt`, `#how`, `#who`, `#trust`, `#free`, `#faq`, `#final-cta`. Every translatable node carries `data-i18n="<key>"` (keys exactly as in the copy deck).

- [ ] **Step 1: Failing test** (append to `test_landing_static.py`)

```python
REQUIRED_IDS = ["hero", "answer", "caption", "cta-form", "phone", "proof", "world", "interrupt",
                "how", "who", "trust", "free", "faq", "final-cta"]
ALLOWED_URL = re.compile(r"https?://(www\.)?(w3\.org|schema\.org|sitemaps\.org|newzring\.)")


def test_index_structure_and_seo():
    html = (LANDING / "index.html").read_text()
    for ident in REQUIRED_IDS:
        assert f'id="{ident}"' in html, ident
    assert re.search(r'<html[^>]+lang="en"', html)
    assert html.count("<h1") == 1
    for needle in ('name="description"', 'property="og:title"', 'rel="canonical"', "application/ld+json", 'name="viewport"'):
        assert needle in html, needle
    assert "prefers-reduced-motion" in (LANDING / "styles.css").read_text()


def test_no_third_party_urls_anywhere():
    for path in LANDING.rglob("*"):
        if path.suffix in {".html", ".css", ".js", ".json", ".xml", ".txt"}:
            offenders = [u for u in re.findall(r"https?://[^\s\"')<>]+", path.read_text()) if not ALLOWED_URL.match(u)]
            assert not offenders, (path.name, offenders)
```
(`https://newzring.example/` is the placeholder canonical/OG base until the real domain exists; keep it in one constant place — the `<link rel="canonical">` and `og:url` — and list the swap in the Definition of done.)

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** with the `frontend-design` skill and the *Design brief*. Deliverables: design tokens in `:root` (light + dark via `@media (prefers-color-scheme: dark)` guarded with `:root:not([data-theme="light"])`, `clamp()` type scale, spacing, radii, shadows, one accent + one "ring glow"), all 11 sections mobile-first, the hero phone card in its **ringing, un-answered** static state, semantic landmarks with skip link, JSON-LD `Organization` + `WebSite` + `FAQPage` (built from the FAQ copy), meta description ≤ 155 chars: `NewzRing phones you every day with a 5-minute news briefing on only your topics — in Hindi, Hinglish or English. Free for 5 days.`, OG/Twitter tags, `favicon.svg`, and `og.png` (1200×630, saved from a browser-pane screenshot of the hero).
- [ ] **Step 4: Visual QA** in the browser pane at 375/768/1280 px, light/dark, reduced motion; fix overlaps before moving on.
- [ ] **Step 5: Run the tests → PASS. Commit** — `git add newtalk/landing newtalk/tests/unit/test_landing_static.py && git commit -m "feat(landing): design system, page skeleton and hero"`

---

### Task 4: Interactions — answer the call, pick your world, interrupt me, language toggle, CTA

**Files:** Create `newtalk/landing/landing.js`, `copy.json`; modify `index.html` (`<script type="module" src="landing.js" defer></script>`); tests `test_landing_js.py` and an i18n test in `test_landing_static.py`.

**Interfaces:** Consumes `samples.json`, `copy.json`, the Task 3 ids. Exports pure helpers from `landing.js`: `currentSentenceIndex(sentences, t) -> number` (index of the last sentence with `sentence.t <= t`, `-1` before the first), `normalizeIndianPhone(raw) -> string | null` (10 digits, same rules as the backend's `normalize_in_phone`), `buildSignupUrl(digits) -> string` (`/app/#/login?phone=<digits>`).

- [ ] **Step 1: Failing tests**

```python
# newtalk/tests/unit/test_landing_js.py
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "landing" / "landing.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run(expr: str):
    code = f"import * as m from '{JS.as_uri()}'; console.log(JSON.stringify({expr}));"
    out = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_phone_normalisation_matches_backend_rules():
    assert run("m.normalizeIndianPhone('+91 98765-43210')") == "9876543210"
    assert run("m.normalizeIndianPhone('09876543210')") == "9876543210"
    assert run("m.normalizeIndianPhone('919876543210')") == "9876543210"
    assert run("m.normalizeIndianPhone('5876543210')") is None
    assert run("m.normalizeIndianPhone('12345')") is None


def test_signup_url_and_caption_sync():
    assert run("m.buildSignupUrl('9876543210')") == "/app/#/login?phone=9876543210"
    sents = "[{t:0},{t:3.2},{t:7.9}]"
    assert run(f"[m.currentSentenceIndex({sents}, -1), m.currentSentenceIndex({sents}, 0), "
               f"m.currentSentenceIndex({sents}, 5), m.currentSentenceIndex({sents}, 99)]") == [-1, 0, 1, 2]
```

```python
# append to test_landing_static.py
def test_every_i18n_key_exists_in_both_languages():
    html = (LANDING / "index.html").read_text()
    keys = set(re.findall(r'data-i18n="([^"]+)"', html))
    copy = json.loads((LANDING / "copy.json").read_text())
    assert keys and keys <= set(copy["en"]) and keys <= set(copy["hinglish"])
    assert set(copy["en"]) == set(copy["hinglish"])
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement `landing.js`** (Node ≥ 22 auto-detects ESM, so the file is importable by the test; keep every DOM access inside a `boot()` that runs only `if (typeof document !== "undefined")`):
  1. **Answer**: on click create/reuse one `Audio` for the current language's hero clip and call `play()` inside the handler; on `timeupdate` use `currentSentenceIndex` to reveal captions up to that sentence in `#caption` (`aria-live="polite"`) and light the matching tag chips; on `ended` show "Replay" and a CTA nudge; on `play()` rejection show the retry hint (no console spam). The ringing animation stops once answered and is absent under `prefers-reduced-motion`.
  2. **Pick your world**: render nine chips from `samples.json.topics`; selecting one sets `aria-pressed="true"` on it (false on others), swaps the caption-card text to `line[lang]`, and a ▶ button plays `audio[lang]`. Only one audio element may play at any time site-wide (stop the other first).
  3. **Interrupt me**: four bubbles from `copy.json` keys `interrupt.user1/jiya1/user2/jiya2`, revealed once via `IntersectionObserver` with staggered timing, Replay button; under reduced motion show all immediately.
  4. **Language toggle**: swap every `data-i18n` node's text from `copy.json[lang]`, set `<html lang>` to `en` or `hi-Latn`, persist the choice in `localStorage` (try/catch), switch audio sources, keep scroll position.
  5. **CTA form** (`#cta-form`, also the final CTA): on submit run `normalizeIndianPhone`; invalid → `preventDefault`, show `phone.error` in a `role="alert"` node; valid → `preventDefault`, `location.href = buildSignupUrl(digits)`. Without JS the plain GET to `/app/?phone=…` still works. The number is never sent to any server from the landing page.
  `copy.json` is `{"en": {...}, "hinglish": {...}}` containing **every** key of the copy deck plus `faq.1.q … faq.8.a` for both languages (same key set in both).
- [ ] **Step 4: Verify in the browser** (answer flow with real audio and synced captions; chips; interrupt demo + replay; toggle; invalid/valid CTA; keyboard-only; reduced-motion emulation; autoplay-denied path). Run `.venv/bin/python -m pytest newtalk/tests/unit -q` → PASS.
- [ ] **Step 5: Commit** — `git add newtalk/landing newtalk/tests/unit && git commit -m "feat(landing): answer demo, topic chips, interrupt demo, language toggle and CTA"`

---

### Task 5: Legal pages and SEO files

**Files:** Create `newtalk/landing/privacy.html`, `terms.html`, `sitemap.xml`; update `robots.txt`; extend `test_landing_static.py`.

- [ ] **Step 1: Failing test**

```python
def test_legal_pages_and_sitemap():
    for name, must in (("privacy.html", ["30 days", "audio", "phone number", "hash"]), ("terms.html", ["trial", "not financial advice"])):
        html = (LANDING / name).read_text()
        assert html.count("<h1") == 1 and 'href="/"' in html
        for word in must:
            assert word.lower() in html.lower(), (name, word)
    sitemap = (LANDING / "sitemap.xml").read_text()
    for loc in ("/privacy.html", "/terms.html"):
        assert loc in sitemap
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Write the pages** in plain language (EN, with a two-line Hinglish summary at the top). Privacy must state accurately: what we collect (phone number, name, topics, call time, language, text transcripts); why (to call you and run your login); **no audio is stored**; transcripts kept **30 days**; processor categories (SMS, telephony, speech-to-text, text-to-speech, language-model providers — categories not vendor names); that a one-way **hash** of the number is kept after deletion only to prevent repeat free trials; how to pause/stop/delete (dashboard, "press 9"); calling window 7 am–9 pm IST; contact email; last-updated date. Terms must state: acceptable use; trial ("5 days; we'll tell you before anything changes"); news is informational and **not financial advice**; no guarantee of call delivery; governing law/jurisdiction as a clearly marked placeholder for counsel. Both pages carry `<p class="draft">Draft for legal review</p>` (removed before launch — see Definition of done). `sitemap.xml` lists `/`, `/privacy.html`, `/terms.html` using relative-to-domain URLs with the `https://newzring.example` placeholder; `robots.txt` keeps `Allow: /` and the sitemap line.
- [ ] **Step 4: Run → PASS. Commit** — `git add newtalk/landing newtalk/tests/unit/test_landing_static.py && git commit -m "feat(landing): privacy, terms, sitemap and robots"`

---

### Task 6: Performance, accessibility and polish

**Files:** any landing file as needed; extend `test_landing_static.py`.

- [ ] **Step 1: Budget test (fails until trimmed if oversized)**

```python
def test_first_load_budget():
    names = ("index.html", "styles.css", "landing.js", "copy.json", "samples.json", "favicon.svg")
    assert sum((LANDING / n).stat().st_size for n in names) <= 120_000
```
- [ ] **Step 2: Lighthouse** (Chrome DevTools MCP `lighthouse_audit`, mobile) on `http://localhost:8000/`; record the four scores + LCP/CLS; fix until every target in *Global Constraints* is met (typical: `fetchpriority="high"` on the LCP element, inline critical CSS, `font-display: swap` or no webfont, explicit `width`/`height`, `preload="none"` on audio, lazy-render below-the-fold sections).
- [ ] **Step 3: Accessibility pass:** heading order, landmark names, button/link names, `aria-pressed` on chips, `aria-live` caption, focus order and visible focus, contrast in both themes, 200 % zoom, 320 px.
- [ ] **Step 4: Real-device check** on an Android phone (LAN or tunnel): audio plays after tapping Answer, no layout shift when captions appear, tap targets comfortable, dark mode OK.
- [ ] **Step 5: Run the whole unit suite → PASS. Commit** — `git commit -am "perf(landing): hit lighthouse and a11y targets"` (put the four scores in the commit body).

---

## Definition of done
- [ ] `.venv/bin/python -m pytest newtalk/tests/unit -q` is green (landing static, route, JS-logic and size-budget tests included).
- [ ] Lighthouse mobile ≥ 90 / 95 / 95 / 95 recorded in the Task 6 commit.
- [ ] `/` shows the landing; `/app/`, `/health`, `/api/*` still work; no console errors; DevTools Network shows no third-party requests.
- [ ] The three interactions work with keyboard, touch, reduced motion, and with audio blocked.
- [ ] A valid number on the CTA lands on `/app/#/login?phone=…` pre-filled (needs Part 1; if Part 1 is not merged, verify the URL only).
- [ ] **Owner actions before public launch (not code):** replace the placeholder domain (`newzring.example`) in canonical/OG/sitemap and the contact email; remove the `class="draft"` banners after counsel review; confirm trademark clearance for "NewzRing"; confirm the "N+ sources" number; add analytics only if you accept a consent banner.

## Hand-off to the next parts
- Part 4 (deployment) serves this directory unchanged and swaps the placeholder domain via a one-line `sed` in its deploy script.
- If Part 1 changes the login route, update `buildSignupUrl` and its test together.
