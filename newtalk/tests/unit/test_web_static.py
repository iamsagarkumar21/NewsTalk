from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def test_dashboard_has_phone_login_and_no_telegram():
    js = (WEB / "app.js").read_text()
    html = (WEB / "index.html").read_text()
    assert "/auth/otp/request" in js and "/auth/otp/verify" in js
    assert "telegram" not in js.lower() and "telegram" not in html.lower()
    assert "NewzRing" in html
    assert 'autocomplete="one-time-code"' in js.replace("'", '"') or "one-time-code" in js


def test_dashboard_loads_no_third_party_assets():
    for name in ("index.html", "app.js", "style.css"):
        text = (WEB / name).read_text()
        assert "https://" not in text.replace("https://wa.me", ""), name
        assert "telegram" not in text.lower(), name


def test_dashboard_has_no_inline_scripts_or_handlers():
    html = (WEB / "index.html").read_text()
    assert "<script>" not in html
    assert " onclick=" not in html.lower()
