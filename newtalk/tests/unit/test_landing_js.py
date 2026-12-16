import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "landing" / "landing.js"
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)


def run(expr: str):
    code = f"import * as m from '{JS.as_uri()}'; console.log(JSON.stringify({expr}));"
    out = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_phone_normalisation_matches_backend_rules():
    assert run("m.normalizeIndianPhone('+91 98765-43210')") == "9876543210"
    assert run("m.normalizeIndianPhone('09876543210')") == "9876543210"
    assert run("m.normalizeIndianPhone('919876543210')") == "9876543210"
    assert run("m.normalizeIndianPhone('00919876543210')") == "9876543210"
    assert run("m.normalizeIndianPhone('98765 43210')") == "9876543210"
    assert run("m.normalizeIndianPhone('5876543210')") is None
    assert run("m.normalizeIndianPhone('12345')") is None
    assert run("m.normalizeIndianPhone('')") is None
    assert run("m.normalizeIndianPhone(null)") is None


def test_normalisation_agrees_with_backend_on_a_sample_set():
    from newtalk.auth.phone import normalize_in_phone

    samples = [
        "+91 98765-43210",
        "09876543210",
        "919876543210",
        "00919876543210",
        "9876543210",
        "5876543210",
        "12345",
        "98765",
        "+1 415 555 0100",
        "919876543210123",
        "abc",
    ]
    for raw in samples:
        try:
            expected = normalize_in_phone(raw)[3:]
        except ValueError:
            expected = None
        assert run(f"m.normalizeIndianPhone({json.dumps(raw)})") == expected, raw


def test_signup_url_and_caption_sync():
    assert run("m.buildSignupUrl('9876543210')") == "/app/#/login?phone=9876543210"
    sents = "[{t:0},{t:3.2},{t:7.9}]"
    assert run(
        f"[m.currentSentenceIndex({sents}, -1), m.currentSentenceIndex({sents}, 0), "
        f"m.currentSentenceIndex({sents}, 5), m.currentSentenceIndex({sents}, 99)]"
    ) == [-1, 0, 1, 2]
