"""Log hygiene (phone masking, JSON lines) and call-metrics summaries."""

from __future__ import annotations

import datetime
import json
import logging
import math
import re
from pathlib import Path

CALL_METRICS_PATH = Path(__file__).resolve().parents[1] / "logs" / "call_metrics.jsonl"

_PHONE = re.compile(r"\+91[\s-]?\d{5}[\s-]?\d{5}")


def _mask(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group())
    return f"+91 ••••• ••{digits[-3:]}"


def mask_phones(text: str) -> str:
    return _PHONE.sub(_mask, text)


class PhoneMaskFilter(logging.Filter):
    """Rewrites any +91 mobile number in the formatted message to '+91 ••••• ••XYZ'."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string must not hide the record
            return True
        masked = mask_phones(message)
        if masked != message or record.args:
            record.msg, record.args = masked, ()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        return json.dumps(
            {
                "ts": datetime.datetime.fromtimestamp(
                    record.created, datetime.timezone.utc
                ).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "msg": message,
            },
            ensure_ascii=False,
        )


def configure_logging(json_logs: bool = False, level: int = logging.INFO) -> None:
    """Install the phone-masking filter on every root/uvicorn handler (idempotent)."""
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    formatter = (
        JsonFormatter()
        if json_logs
        else logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    handlers = list(root.handlers)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        handlers.extend(logging.getLogger(name).handlers)
    for handler in handlers:
        if not any(isinstance(f, PhoneMaskFilter) for f in handler.filters):
            handler.addFilter(PhoneMaskFilter())
        handler.setFormatter(formatter)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile; None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _stats(values: list[float]) -> dict:
    return {"p50": percentile(values, 50), "p95": percentile(values, 95)}


def summarize_call_metrics(path: Path | None = None) -> dict:
    """Call count and p50/p95 of the voice-quality metrics in logs/call_metrics.jsonl."""
    rows: list[dict] = []
    target = Path(path) if path else CALL_METRICS_PATH
    try:
        for line in target.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    first_audio = [
        r["first_audio_s"]
        for r in rows
        if isinstance(r.get("first_audio_s"), (int, float))
    ]
    barge = [
        v
        for r in rows
        for v in (r.get("barge_in_ms") or [])
        if isinstance(v, (int, float))
    ]
    answer = [
        v
        for r in rows
        for v in (r.get("answer_latency_ms") or [])
        if isinstance(v, (int, float))
    ]
    return {
        "calls": len(rows),
        "first_audio_s": _stats(first_audio),
        "barge_in_ms": _stats(barge),
        "answer_latency_ms": _stats(answer),
    }
