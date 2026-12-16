from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CallMetrics:
    user_id: int | None
    attempt_id: int | None = None
    started_at: float = 0.0
    first_audio_s: float | None = None
    barge_in_ms: list[float] = field(default_factory=list)
    answer_latency_ms: list[float] = field(default_factory=list)
    backchannels: int = 0
    commands: int = 0
    ended_reason: str | None = None
    _vad_t: float | None = None
    _final_t: float | None = None

    def note_vad(self, t: float) -> None:
        self._vad_t = t

    def note_interrupt(self, t: float) -> None:
        if self._vad_t is not None:
            self.barge_in_ms.append(round((t - self._vad_t) * 1000, 1))
            self._vad_t = None

    def note_final(self, t: float) -> None:
        self._final_t = t

    def note_audio(self, t: float) -> None:
        if self.first_audio_s is None:
            self.first_audio_s = t - self.started_at
        if self._final_t is not None:
            self.answer_latency_ms.append(round((t - self._final_t) * 1000, 1))
            self._final_t = None

    def to_dict(self, duration_s: float) -> dict:
        return {
            "user_id": self.user_id, "attempt_id": self.attempt_id, "duration_s": duration_s,
            "first_audio_s": self.first_audio_s, "barge_in_ms": self.barge_in_ms,
            "answer_latency_ms": self.answer_latency_ms, "backchannels": self.backchannels,
            "commands": self.commands, "ended_reason": self.ended_reason,
        }


def emit_metrics(metrics: CallMetrics, duration_s: float, path: Path | None = None) -> None:
    target = path or Path(__file__).resolve().parents[2] / "logs" / "call_metrics.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as handle:
        handle.write(json.dumps(metrics.to_dict(duration_s)) + "\n")
