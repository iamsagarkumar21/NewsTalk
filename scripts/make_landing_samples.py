"""Build-time only: renders landing sample audio with edge-tts and records caption timings.

Each hero line is rendered as its own clip, its true duration is measured, and the clips are concatenated.
Caption times are therefore exact and do not depend on the service's sentence/word boundary events.
Run with network access:  .venv/bin/python scripts/make_landing_samples.py
"""

import asyncio
import json
from pathlib import Path

import edge_tts
import miniaudio

OUT = Path(__file__).resolve().parent.parent / "newtalk" / "landing"
VOICES = {"en": "en-IN-NeerjaNeural", "hinglish": "hi-IN-SwaraNeural"}
RATE = {"en": "+0%", "hinglish": "+0%"}
HERO_RATE = {"en": "+6%", "hinglish": "+8%"}  # hero only; keeps the whole audio set under 1 MB

HERO = {
    "en": [
        ("Good morning Asha. Here's your five minutes.", []),
        (
            "Sensex slipped about two hundred points as foreign investors sold IT stocks.",
            ["Markets"],
        ),
        ("India won the first T20 by six wickets.", ["Cricket"]),
        (
            "New rule: companies must label AI-made content.",
            ["Tech"],
        ),
    ],
    "hinglish": [
        ("Good morning Asha। आपके पाँच minute शुरू।", []),
        (
            "Sensex करीब दो सौ points गिरा, IT stocks पर दबाव रहा।",
            ["Markets"],
        ),
        ("Cricket में India ने पहला T20 छह wickets से जीता।", ["Cricket"]),
        (
            "नया नियम: AI से बने content पर label लगाना होगा।",
            ["Tech"],
        ),
    ],
}

TOPICS = {
    "tech": (
        {"en": "Tech", "hinglish": "Tech"},
        {
            "en": "A new AI model can now draft code reviews in seconds, and developers are testing it this week.",
            "hinglish": "एक नया AI model अब seconds में code review लिख सकता है, और developers इस हफ्ते इसे test कर रहे हैं।",
        },
    ),
    "markets": (
        {"en": "Markets", "hinglish": "Market"},
        {
            "en": "Nifty ended near its day's high, led by banks, while IT stocks stayed under pressure.",
            "hinglish": "Nifty दिन के high के पास बंद हुआ, banks ने साथ दिया, लेकिन IT stocks पर दबाव रहा।",
        },
    ),
    "economy": (
        {"en": "Economy", "hinglish": "Economy"},
        {
            "en": "Retail inflation eased a little last month, which could give the RBI more room on rates.",
            "hinglish": "पिछले महीने retail inflation थोड़ी कम हुई, जिससे RBI को rates पर थोड़ी और गुंजाइश मिल सकती है।",
        },
    ),
    "politics": (
        {"en": "Politics", "hinglish": "Politics"},
        {
            "en": "Parliament's session opens with a new bill on digital privacy at the top of the agenda.",
            "hinglish": "Parliament का session शुरू हुआ, और digital privacy पर एक नया bill agenda में सबसे ऊपर है।",
        },
    ),
    "geopolitics": (
        {"en": "World", "hinglish": "Duniya"},
        {
            "en": "India and the EU restarted trade talks, with tariffs on cars and steel the main sticking points.",
            "hinglish": "India और EU ने trade talks फिर शुरू किए, और cars व steel पर tariffs मुख्य मुद्दे हैं।",
        },
    ),
    "science": (
        {"en": "Science", "hinglish": "Science"},
        {
            "en": "A space mission has sent back its first clear images of a distant asteroid.",
            "hinglish": "एक space mission ने एक दूर के asteroid की पहली साफ़ images भेजी हैं।",
        },
    ),
    "health": (
        {"en": "Health", "hinglish": "Health"},
        {
            "en": "Doctors are urging early flu shots this season as cases start rising in several cities.",
            "hinglish": "कई शहरों में cases बढ़ने लगे हैं, इसलिए doctors इस season में flu shot जल्दी लगवाने को कह रहे हैं।",
        },
    ),
    "sports": (
        {"en": "Sports", "hinglish": "Khel"},
        {
            "en": "India's openers put on a hundred-run stand to set up a comfortable chase in the second T20.",
            "hinglish": "दूसरे T20 में India के openers ने सौ runs की partnership की और chase आसान कर दिया।",
        },
    ),
    "entertainment": (
        {"en": "Bollywood", "hinglish": "Bollywood"},
        {
            "en": "A much-awaited Hindi film dropped its trailer today and fans are already talking about the music.",
            "hinglish": "एक बहुप्रतीक्षित Hindi film का trailer आज आया और fans music की बातें कर रहे हैं।",
        },
    ),
}


async def synth(text: str, voice: str, rate: str) -> bytes:
    audio = bytearray()
    async for chunk in edge_tts.Communicate(text, voice, rate=rate).stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError(f"no audio returned for {text[:40]!r}")
    return bytes(audio)


async def render_hero(lang: str, lines: list[tuple[str, list[str]]]) -> dict:
    clips = [await synth(text, VOICES[lang], HERO_RATE[lang]) for text, _ in lines]
    sentences, cursor = [], 0.0
    for (text, tags), clip in zip(lines, clips):
        sentences.append({"t": round(cursor, 2), "text": text, "tags": tags})
        cursor += miniaudio.mp3_get_info(clip).duration
    (OUT / "audio" / f"hero-{lang}.mp3").write_bytes(b"".join(clips))
    return {
        "audio": f"audio/hero-{lang}.mp3",
        "sentences": sentences,
        "duration": round(cursor, 1),
    }


async def main() -> None:
    (OUT / "audio").mkdir(parents=True, exist_ok=True)
    result: dict = {"hero": {}, "topics": {}}
    for lang, lines in HERO.items():
        result["hero"][lang] = await render_hero(lang, lines)
    for slug, (label, line) in TOPICS.items():
        entry = {"label": label, "line": line, "audio": {}}
        for lang in VOICES:
            clip = await synth(line[lang], VOICES[lang], RATE[lang])
            (OUT / "audio" / f"topic-{slug}-{lang}.mp3").write_bytes(clip)
            entry["audio"][lang] = f"audio/topic-{slug}-{lang}.mp3"
        result["topics"][slug] = entry
    (OUT / "samples.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n"
    )


if __name__ == "__main__":
    asyncio.run(main())
