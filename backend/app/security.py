from collections import defaultdict, deque
import time

from fastapi import HTTPException, Request, status


TRUSTED_PROXIES = frozenset({"127.0.0.1", "::1"})


def client_ip(request: Request) -> str:
    """Extract the real client IP from trusted loopback proxy headers, falling back safely."""
    peer = request.client.host if request.client else "unknown"
    if peer in TRUSTED_PROXIES:
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
        forwarded = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded:
            # nginx appends $remote_addr to the right of X-Forwarded-For; the leftmost value is client-spoofable.
            return forwarded.split(",")[-1].strip()
    return peer


class SlidingWindowLimiter:
    """Bounded in-memory sliding-window rate limiter keyed by (bucket, key)."""

    def __init__(self, max_keys: int = 10_000):
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._windows: dict[str, int] = {}
        self._max_keys = max_keys

    def check(self, bucket: str, key: str, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        self._windows[bucket] = max(self._windows.get(bucket, 0), window_seconds)
        cutoff = now - window_seconds
        composite = (bucket, key)
        if composite not in self._hits and len(self._hits) >= self._max_keys:
            self._prune(now, window_seconds)
        entries = self._hits[composite]
        while entries and entries[0] <= cutoff:
            entries.popleft()
        if len(entries) >= limit:
            retry_after = max(1, int(window_seconds - (now - entries[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        entries.append(now)

    def _prune(self, now: float, default_window: int) -> None:
        stale = [
            k for k, q in self._hits.items()
            if not q or (now - q[-1]) > self._windows.get(k[0], default_window)
        ]
        for k in stale:
            del self._hits[k]
        if len(self._hits) >= self._max_keys:
            # Drop oldest half to keep memory bounded under distributed flood
            for k in list(self._hits.keys())[: self._max_keys // 2]:
                del self._hits[k]

    def clear(self) -> None:
        self._hits.clear()
        self._windows.clear()


rate_limiter = SlidingWindowLimiter()
