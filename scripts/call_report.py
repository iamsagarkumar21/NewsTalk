#!/usr/bin/env python3
"""Summarise logs/call_metrics.jsonl: latency percentiles, call length and why calls ended.

    python scripts/call_report.py [path/to/call_metrics.jsonl]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newtalk.observability import CALL_METRICS_PATH, percentile  # noqa: E402


def load(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def fmt(value) -> str:
    return "n/a" if value is None else f"{value:.1f}" if isinstance(value, float) else str(value)


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else CALL_METRICS_PATH
    rows = load(path)
    print(f"calls: {len(rows)}")
    if not rows:
        return 0
    first_audio = [r["first_audio_s"] for r in rows if isinstance(r.get("first_audio_s"), (int, float))]
    print(f"first_audio_s p50: {fmt(percentile(first_audio, 50))}  p95: {fmt(percentile(first_audio, 95))}")
    for key in ("barge_in_ms", "answer_latency_ms"):
        values = [v for r in rows for v in (r.get(key) or []) if isinstance(v, (int, float))]
        print(f"{key} n={len(values)} p50: {fmt(percentile(values, 50))}  p95: {fmt(percentile(values, 95))}")
        if values:
            print(f"  values: {sorted(values)}")
    durations = [r["duration_s"] for r in rows if isinstance(r.get("duration_s"), (int, float))]
    if durations:
        print(f"mean duration_s: {sum(durations) / len(durations):.1f}")
    reasons = Counter(r.get("ended_reason") or "unknown" for r in rows)
    print("ended_reason share:")
    for reason, count in reasons.most_common():
        print(f"  {reason}: {count / len(rows):.0%} ({count})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
