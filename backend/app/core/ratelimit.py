"""限流与 SSE 并发闸门（开发文档 11.1）。

进程内实现：单实例够用；多实例时把 ``SlidingWindowLimiter`` 换成 Redis 计数即可。
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    """滑动窗口限流：窗口内最多 ``limit`` 次。"""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int, int]:
        """返回 ``(是否放行, 剩余次数, 建议重试秒数)``。"""
        now = time.monotonic()
        with self._lock:
            events = self._events[key]
            while events and now - events[0] >= self.window_seconds:
                events.popleft()

            if len(events) >= self.limit:
                retry_after = max(int(self.window_seconds - (now - events[0])), 1)
                return False, 0, retry_after

            events.append(now)
            return True, self.limit - len(events), 0

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


class ConcurrentConnectionGate:
    """并发连接数闸门（SSE 用）。"""

    def __init__(self, max_per_key: int) -> None:
        self.max_per_key = max_per_key
        self._active: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()

    def acquire(self, key: str) -> bool:
        with self._lock:
            if self._active[key] >= self.max_per_key:
                return False
            self._active[key] += 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            self._active[key] = max(self._active.get(key, 0) - 1, 0)

    def active(self, key: str) -> int:
        with self._lock:
            return self._active.get(key, 0)

    def reset(self) -> None:
        with self._lock:
            self._active.clear()
