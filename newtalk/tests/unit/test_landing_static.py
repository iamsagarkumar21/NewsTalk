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
