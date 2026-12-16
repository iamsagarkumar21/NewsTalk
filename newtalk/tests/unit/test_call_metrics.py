import json

from newtalk.voice.metrics import CallMetrics, emit_metrics


def test_metrics_math_and_jsonl(tmp_path):
    m = CallMetrics(user_id=7, started_at=100.0)
    m.note_audio(101.2)
    assert round(m.first_audio_s, 2) == 1.2
    m.note_vad(110.0)
    m.note_interrupt(110.3)
    m.note_final(111.0)
    m.note_audio(112.4)
    assert [round(x) for x in m.barge_in_ms] == [300] and [round(x) for x in m.answer_latency_ms] == [1400]
    m.backchannels = 2
    m.ended_reason = "wrapup"
    path = tmp_path / "m.jsonl"
    emit_metrics(m, duration_s=290.0, path=path)
    row = json.loads(path.read_text().splitlines()[0])
    assert row["user_id"] == 7 and row["backchannels"] == 2 and row["duration_s"] == 290.0
    assert row["ended_reason"] == "wrapup" and row["barge_in_ms"] == [300.0]
