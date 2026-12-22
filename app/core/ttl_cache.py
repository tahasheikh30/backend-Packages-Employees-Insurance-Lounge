"""A value that is the same for everyone, kept in memory for a short time."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from typing import Generic, TypeVar

T = TypeVar("T")


class CachedValue(Generic[T]):
    """One value, rebuilt when it is older than `seconds` or `key` changes. When it runs out only one caller rebuilds it while the
    others wait for that answer, so thousands of people arriving together cost one database read. `seconds=0` never keeps it."""

    def __init__(self, seconds: float, now: Callable[[], float] = time.monotonic) -> None:
        self._seconds, self._now = seconds, now
        self._lock = threading.Lock()
        self._entry: tuple[Hashable, float, T] | None = None

    def get(self, key: Hashable, build: Callable[[], T]) -> T:
        if self._seconds <= 0:
            return build()
        hit = self._fresh(key)
        if hit is None:
            with self._lock:
                hit = self._fresh(key)
                if hit is None:
                    hit = (key, self._now(), build())
                    self._entry = hit
        return hit[2]

    def _fresh(self, key: Hashable) -> tuple[Hashable, float, T] | None:
        e = self._entry
        return e if e is not None and e[0] == key and self._now() - e[1] < self._seconds else None
