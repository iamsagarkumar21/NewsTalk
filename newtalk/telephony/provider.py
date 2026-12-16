from __future__ import annotations

from typing import Protocol


class TelephonyError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class TelephonyProvider(Protocol):
    def place_call(self, *, to_e164: str, token: str, attempt_id: int) -> str: ...


class FakeTelephony:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_next: TelephonyError | None = None

    def place_call(self, *, to_e164: str, token: str, attempt_id: int) -> str:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        self.calls.append({"to": to_e164, "token": token, "attempt_id": attempt_id})
        return f"CA-fake-{len(self.calls)}"
