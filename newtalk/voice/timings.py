from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SessionTimings:
    barge_resume_s: float = 2.0   # resume after an interruption that produced no words
    pause_s: float = 25.0         # how long "ruko" keeps Jiya quiet
    vad_hold_s: float = 0.8       # speech-like activity without words this long still interrupts
    idle_prompt_s: float = 8.0    # Q&A silence before the gentle prompt
    idle_goodbye_s: float = 8.0   # further silence before a polite goodbye
    call_max_s: float = 0.0       # hard cap; 0 = unlimited (browser/legacy)
    wrapup_s: float = 0.0         # start closing line here; 0 = never
