"""Per-host token-bucket rate limiting.

Why a token bucket: it enforces an average rate (e.g. 1 request / 2 s) while allowing a small
burst, and it is trivial to reason about in an interview. One bucket per host, shared by every
resource in the process, so two resources hitting the same site cannot double the rate.
Thread-safe (dlt may extract resources in threads) and usable from asyncio.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class TokenBucket:
    """`rate` tokens per second, at most `capacity` tokens stored."""

    rate: float
    capacity: float = 1.0
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _tokens: float = field(init=False)
    _updated: float = field(init=False)
    _lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _blocked_until: float = field(init=False, default=0.0)

    def __post_init__(self) -> None:
        if self.rate <= 0:
            raise ValueError("rate must be > 0")
        self._tokens = self.capacity
        self._updated = self.clock()

    def _refill(self, now: float) -> None:
        self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.rate)
        self._updated = now

    def _reserve(self) -> float:
        """Take one token; return how long the caller must wait before using it."""
        with self._lock:
            now = self.clock()
            self._refill(now)
            self._tokens -= 1.0
            wait = 0.0 if self._tokens >= 0 else -self._tokens / self.rate
            return max(wait, self._blocked_until - now)

    def acquire(self) -> float:
        """Block until a request may be sent. Returns the seconds waited."""
        wait = self._reserve()
        if wait > 0:
            self.sleep(wait)
        return wait

    async def acquire_async(self) -> float:
        wait = self._reserve()
        if wait > 0:
            await asyncio.sleep(wait)
        return wait

    def block_for(self, seconds: float) -> None:
        """Server said Retry-After: nobody talks to this host for `seconds`."""
        with self._lock:
            self._blocked_until = max(self._blocked_until, self.clock() + seconds)


class RateLimiterRegistry:
    """One bucket per host; per-host rate overrides for sources with stricter terms."""

    def __init__(self, default_rate: float, overrides: dict[str, float] | None = None) -> None:
        self.default_rate = default_rate
        self.overrides = overrides or {}
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def for_host(self, host: str) -> TokenBucket:
        with self._lock:
            bucket = self._buckets.get(host)
            if bucket is None:
                bucket = TokenBucket(rate=self.overrides.get(host, self.default_rate))
                self._buckets[host] = bucket
            return bucket
