from __future__ import annotations

import re
from enum import Enum

from newtalk.voice.intents import ACK, classify_utterance

_NOISE = {"uh", "uhh", "um", "umm", "er", "ah", "aa", "aah", "oh", "arre", "mm", "hmm", "hm", "mhm"}
_TOKEN = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)


class Decision(Enum):
    HOLD = "hold"
    INTERRUPT = "interrupt"
    DISMISS = "dismiss"


def is_backchannel(text: str) -> bool:
    tokens = [t for t in _TOKEN.findall(text.lower())]
    if not tokens:
        return True
    if all(t in _NOISE for t in tokens):
        return True
    return classify_utterance(text) == ACK


class BargeInPolicy:
    """Decides whether the caller is really taking the floor.

    Fillers ("hmm", "haan", "ok") are listening noises: Jiya keeps talking. Real words, or speech-like
    activity lasting `vad_hold_s` with no words yet, make her stop.
    """

    def __init__(self, vad_hold_s: float = 0.8):
        self.vad_hold_s = vad_hold_s
        self.active = False
        self._started = 0.0
        self._interrupted = False

    def reset(self) -> None:
        self.active = False
        self._interrupted = False

    def on_vad_start(self, now: float) -> None:
        if not self.active:
            self.active = True
            self._started = now
            self._interrupted = False

    def _interrupt_once(self) -> Decision:
        if self._interrupted:
            return Decision.HOLD
        self._interrupted = True
        return Decision.INTERRUPT

    def on_interim(self, text: str, now: float) -> Decision:
        self.on_vad_start(now)
        if is_backchannel(text):
            return Decision.HOLD
        return self._interrupt_once()

    def tick(self, now: float) -> Decision:
        if self.active and not self._interrupted and now - self._started >= self.vad_hold_s:
            return self._interrupt_once()
        return Decision.HOLD

    def on_final(self, text: str, now: float) -> Decision:
        was_interrupted = self._interrupted
        self.reset()
        if was_interrupted:
            return Decision.HOLD
        return Decision.DISMISS if is_backchannel(text) else Decision.INTERRUPT
