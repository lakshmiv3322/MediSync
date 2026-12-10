"""Thread-safe sliding-window rate limiter for LLM-backed API endpoints."""

from __future__ import annotations

from collections import deque
import math
import threading
import time

from fastapi import Request, Response

from app.core.config import settings


class RateLimitExceededError(Exception):
    """Raised when a client exceeds the configured request quota for a window."""

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: int,
        retry_after_seconds: int,
        reset_epoch: int,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.retry_after_seconds = max(1, retry_after_seconds)
        self.reset_epoch = reset_epoch
        super().__init__(
            f"Rate limit exceeded for AI endpoints ({limit} requests per {window_seconds}s). "
            f"Retry in {self.retry_after_seconds}s."
        )


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter keyed by (bucket, client_ip)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def clear(self) -> None:
        """Reset all tracked request counters (used in automated tests)."""
        with self._lock:
            self._hits.clear()

    def check_and_record(
        self,
        *,
        bucket: str,
        client_key: str,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> tuple[int, int]:
        """Record a request or raise ``RateLimitExceededError`` if quota is exhausted.

        Returns:
            (remaining_requests_in_window, reset_unix_timestamp)
        """
        current = time.time() if now is None else now
        cutoff = current - float(window_seconds)
        key = (bucket, client_key)

        with self._lock:
            entries = self._hits.setdefault(key, deque())
            while entries and entries[0] <= cutoff:
                entries.popleft()

            if len(entries) >= limit:
                oldest = entries[0]
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - current)))
                reset_epoch = int(math.ceil(oldest + window_seconds))
                raise RateLimitExceededError(
                    limit=limit,
                    window_seconds=window_seconds,
                    retry_after_seconds=retry_after,
                    reset_epoch=reset_epoch,
                )

            entries.append(current)
            remaining = max(0, limit - len(entries))
            reset_epoch = int(math.ceil(entries[0] + window_seconds))
            return remaining, reset_epoch


_LLM_RATE_LIMITER = SlidingWindowRateLimiter()


def reset_rate_limiter() -> None:
    """Reset the shared LLM endpoint rate limiter state."""
    _LLM_RATE_LIMITER.clear()


def _extract_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "").strip()
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def limit_llm_requests(request: Request, response: Response) -> None:
    """FastAPI dependency enforcing rate limits on /api/explain/* and /api/ask."""
    if not settings.llm_rate_limit_enabled:
        return

    limit = max(1, settings.llm_rate_limit_requests)
    window = max(1, settings.llm_rate_limit_window_seconds)
    client_ip = _extract_client_ip(request)

    remaining, reset_epoch = _LLM_RATE_LIMITER.check_and_record(
        bucket="llm",
        client_key=client_ip,
        limit=limit,
        window_seconds=window,
    )
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(reset_epoch)
