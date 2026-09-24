from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindow:
    """In-memory sliding-window limiter. check() returns seconds to wait, or 0 when allowed."""

    def __init__(self, clock=time.time, max_idents: int = 50000):
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()
        self._clock = clock
        self._max = max_idents

    def check(self, ident: str, limit: int, window: float = 60.0) -> int:
        now = self._clock()
        with self._lock:
            if len(self._hits) > self._max:
                for k in [k for k, q in self._hits.items() if not q or q[-1] < now - window]:
                    self._hits.pop(k, None)
                if len(self._hits) > self._max:
                    self._hits.clear()
            q = self._hits.setdefault(ident, deque())
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(q[0] + window - now) + 1)
            q.append(now)
            return 0
