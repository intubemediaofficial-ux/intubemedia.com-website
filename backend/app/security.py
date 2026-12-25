from collections import defaultdict, deque
import time

from fastapi import HTTPException, Request, status


def client_ip(request: Request) -> str:
    """Extract the real client IP set by nginx (X-Real-IP), falling back safely."""
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        # nginx appends $remote_addr to the right of X-Forwarded-For; the leftmost value is client-spoofable.
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


class SlidingWindowLimiter:
    """Bounded in-memory sliding-window rate limiter keyed by (bucket, key)."""

    def __init__(self, max_keys: int = 10_000):
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._max_keys = max_keys

    def check(self, bucket: str, key: str, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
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

    def _prune(self, now: float, window_seconds: int) -> None:
        stale = [k for k, q in self._hits.items() if not q or (now - q[-1]) > window_seconds]
        for k in stale:
            del self._hits[k]
        if len(self._hits) >= self._max_keys:
            # Drop oldest half to keep memory bounded under distributed flood
            for k in list(self._hits.keys())[: self._max_keys // 2]:
                del self._hits[k]

    def clear(self) -> None:
        self._hits.clear()


rate_limiter = SlidingWindowLimiter()
