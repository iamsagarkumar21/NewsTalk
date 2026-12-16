import io
import json
import logging

from newtalk.observability import (
    PhoneMaskFilter,
    configure_logging,
    percentile,
    summarize_call_metrics,
)


def test_phone_numbers_are_masked_in_messages_and_args():
    f = PhoneMaskFilter()
    rec = logging.LogRecord(
        "x",
        logging.INFO,
        __file__,
        1,
        "dialing %s now (+919876543210)",
        ("+919123456789",),
        None,
    )
    assert f.filter(rec)
    text = rec.getMessage()
    assert "9876543210" not in text and "9123456789" not in text
    assert "••210" in text and "••789" in text


def test_messages_without_numbers_are_untouched():
    f = PhoneMaskFilter()
    rec = logging.LogRecord(
        "x", logging.INFO, __file__, 1, "tick %d done 100%%", (3,), None
    )
    assert f.filter(rec) and rec.getMessage() == "tick 3 done 100%"


def test_configure_logging_masks_through_real_handlers_and_emits_json():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    stream = io.StringIO()
    try:
        root.handlers = [logging.StreamHandler(stream)]
        configure_logging(json_logs=True)
        configure_logging(json_logs=True)  # idempotent: no duplicate filters
        logging.getLogger("t").warning("ringing +919876543210")
        line = json.loads(stream.getvalue().strip().splitlines()[-1])
        assert set(line) == {"ts", "level", "logger", "msg"}
        assert "9876543210" not in line["msg"] and "••210" in line["msg"]
        assert (
            sum(isinstance(f, PhoneMaskFilter) for f in root.handlers[0].filters) == 1
        )
    finally:
        root.handlers, root.level = saved[0], saved[1]


def test_percentile():
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile(list(range(1, 101)), 50) == 50
    assert percentile(list(range(1, 101)), 95) == 95


def test_summarize_call_metrics(tmp_path):
    path = tmp_path / "m.jsonl"
    rows = [
        {"duration_s": 100 + i, "first_audio_s": 1.0 + i / 10, "barge_in_ms": [300 + i]}
        for i in range(10)
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    s = summarize_call_metrics(path)
    assert (
        s["calls"] == 10
        and s["first_audio_s"]["p50"] is not None
        and s["barge_in_ms"]["p95"] >= 300
    )
    assert summarize_call_metrics(tmp_path / "missing.jsonl")["calls"] == 0
