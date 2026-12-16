import json
import subprocess
import sys


def test_report_prints_percentiles(tmp_path):
    path = tmp_path / "m.jsonl"
    rows = [
        {
            "user_id": i,
            "duration_s": 200 + i,
            "first_audio_s": 1.0 + i / 10,
            "barge_in_ms": [300 + i],
            "answer_latency_ms": [1200],
            "backchannels": 1,
            "commands": 0,
            "ended_reason": "wrapup",
        }
        for i in range(10)
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    out = subprocess.run(
        [sys.executable, "scripts/call_report.py", str(path)], capture_output=True, text=True, check=True
    ).stdout
    assert "calls: 10" in out and "first_audio_s p50" in out and "wrapup" in out
    assert "mean duration_s: 204.5" in out


def test_report_handles_a_missing_or_empty_file(tmp_path):
    out = subprocess.run(
        [sys.executable, "scripts/call_report.py", str(tmp_path / "nope.jsonl")],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "calls: 0" in out
