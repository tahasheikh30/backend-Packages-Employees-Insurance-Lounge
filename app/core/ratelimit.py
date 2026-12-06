"""In-memory sliding-window limiter. Correct for one process; use a shared store if the app is scaled out."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0, now: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window, self._now = limit, window_seconds, now
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int]:
        """(allowed, retry_after_seconds)."""
        t = self._now()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= t - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False, max(1, int(q[0] + self.window - t) + 1)
            q.append(t)
            if len(self._hits) > 50_000:                       # bound memory under address spraying
                self._hits.clear()
            return True, 0
