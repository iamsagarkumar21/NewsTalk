import json
import re
from pathlib import Path

LANDING = Path(__file__).resolve().parents[2] / "landing"
SLUGS = {
    "tech",
    "markets",
    "economy",
    "politics",
    "geopolitics",
    "science",
    "health",
    "sports",
    "entertainment",
}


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
            assert (LANDING / topic["audio"][lang]).exists() and topic["line"][
                lang
            ].strip()


def test_audio_budget():
    total = sum(p.stat().st_size for p in (LANDING / "audio").glob("*.mp3"))
    assert total <= 1_000_000, f"{total} bytes of audio"


REQUIRED_IDS = [
    "hero",
    "answer",
    "caption",
    "cta-form",
    "phone",
    "proof",
    "world",
    "interrupt",
    "how",
    "who",
    "trust",
    "free",
    "faq",
    "final-cta",
]
ALLOWED_URL = re.compile(
    r"https?://(www\.)?(w3\.org|schema\.org|sitemaps\.org|newzring\.)"
)


def test_index_structure_and_seo():
    html = (LANDING / "index.html").read_text()
    for ident in REQUIRED_IDS:
        assert f'id="{ident}"' in html, ident
    assert re.search(r'<html[^>]+lang="en"', html)
    assert html.count("<h1") == 1
    for needle in (
        'name="description"',
        'property="og:title"',
        'rel="canonical"',
        "application/ld+json",
        'name="viewport"',
    ):
        assert needle in html, needle
    assert "prefers-reduced-motion" in (LANDING / "styles.css").read_text()


def test_meta_description_length_and_assets_exist():
    html = (LANDING / "index.html").read_text()
    desc = re.search(r'name="description" content="([^"]+)"', html).group(1)
    assert len(desc) <= 155
    for name in ("favicon.svg", "og.png", "fonts/bricolage-latin.woff2"):
        assert (LANDING / name).exists(), name


def test_no_third_party_urls_anywhere():
    for path in LANDING.rglob("*"):
        if path.suffix in {".html", ".css", ".js", ".json", ".xml", ".txt"}:
            offenders = [
                u
                for u in re.findall(r"https?://[^\s\"')<>]+", path.read_text())
                if not ALLOWED_URL.match(u)
            ]
            assert not offenders, (path.name, offenders)


def _i18n_nodes(html: str) -> dict[str, str]:
    import html as htmllib

    found = {}
    for key, inner in re.findall(r'data-i18n="([^"]+)"[^>]*>([^<]*)<', html):
        found.setdefault(key, htmllib.unescape(inner).strip())
    return found


def test_every_i18n_key_exists_in_both_languages():
    html = (LANDING / "index.html").read_text()
    keys = set(re.findall(r'data-i18n="([^"]+)"', html))
    copy = json.loads((LANDING / "copy.json").read_text())
    assert keys and keys <= set(copy["en"]) and keys <= set(copy["hinglish"])
    assert set(copy["en"]) == set(copy["hinglish"])
    assert {f"faq.{n}.{p}" for n in range(1, 9) for p in "qa"} <= set(copy["en"])


def test_english_copy_matches_the_html_so_no_js_and_js_agree():
    copy = json.loads((LANDING / "copy.json").read_text())
    for key, text in _i18n_nodes((LANDING / "index.html").read_text()).items():
        assert copy["en"][key] == text, key


def test_hinglish_ui_copy_is_roman_script():
    copy = json.loads((LANDING / "copy.json").read_text())
    for key, text in copy["hinglish"].items():
        assert not re.search(r"[ऀ-ॿ]", text), key
        assert text.strip(), key


def test_legal_pages_and_sitemap():
    for name, must in (
        ("privacy.html", ["30 days", "audio", "phone number", "hash"]),
        ("terms.html", ["trial", "not financial advice"]),
    ):
        html = (LANDING / name).read_text()
        assert html.count("<h1") == 1 and 'href="/"' in html
        for word in must:
            assert word.lower() in html.lower(), (name, word)
        assert '<p class="draft">Draft for legal review</p>' in html
        assert 'href="/styles.css' in html and 'name="viewport"' in html
    sitemap = (LANDING / "sitemap.xml").read_text()
    for loc in ("/privacy.html", "/terms.html"):
        assert loc in sitemap
    robots = (LANDING / "robots.txt").read_text()
    assert "Allow: /" in robots and "Sitemap: https://newzring.example/sitemap.xml" in robots


def test_first_load_budget():
    names = ("index.html", "styles.css", "landing.js", "copy.json", "samples.json", "favicon.svg")
    assert sum((LANDING / n).stat().st_size for n in names) <= 120_000


def test_above_the_fold_budget_includes_the_font():
    names = ("index.html", "styles.css", "landing.js", "copy.json", "samples.json", "favicon.svg", "fonts/bricolage-latin.woff2")
    assert sum((LANDING / n).stat().st_size for n in names) <= 250_000
