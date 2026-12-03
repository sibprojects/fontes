import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

READ_ONLY = "This is a read-only demo: documents cannot be added or removed"
PRIVATE_HISTORY = "In the demo, each visitor sees only their own questions"
PER_MINUTE = "Too many questions in a minute; please wait a little"
PER_DAY = "You have asked this demo's daily maximum of {n} questions; please come back tomorrow"
DAILY_CAP = "The demo has reached today's question limit; it resets at 00:00 UTC"

_MINUTE = 60.0
_DAY = 86_400.0


def refuse_document_writes(request: Request) -> None:
    if request.app.state.demo:
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY)


def refuse_shared_history(request: Request) -> None:
    if request.app.state.demo:
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRIVATE_HISTORY)


def client_ip(request: Request) -> str:
    """The visitor behind the proxy: the first `X-Forwarded-For` entry, else the peer."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class VisitorLimiter:
    """Rolling per-visitor limits, kept in memory (a restart forgets them)."""

    def __init__(
        self, per_minute: int, per_day: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._per_minute = per_minute
        self._per_day = per_day
        self._clock = clock
        self._asked: dict[str, deque[float]] = {}

    def check(self, ip: str) -> str | None:
        """The refusal detail, or None after recording the question."""
        now = self._clock()
        self._forget_stale(now)
        asked = self._asked.get(ip, deque())
        if len(asked) >= self._per_day:
            return PER_DAY.format(n=self._per_day)
        if sum(1 for t in asked if now - t < _MINUTE) >= self._per_minute:
            return PER_MINUTE
        self._asked.setdefault(ip, asked).append(now)
        return None

    def _forget_stale(self, now: float) -> None:
        for ip in list(self._asked):
            asked = self._asked[ip]
            while asked and now - asked[0] >= _DAY:
                asked.popleft()
            if not asked:
                del self._asked[ip]
