"""Polite HTTP client used by every source.

Each request: per-host rate limit → GET with timeout → retry on 429/5xx/network errors with
exponential backoff + jitter, honouring `Retry-After` → one structured log line. An optional
on-disk cache (dev only) avoids hitting sources while iterating on parsers.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from jobpulse.config import Settings, get_settings
from jobpulse.ingestion.ratelimit import RateLimiterRegistry
from jobpulse.logging import get_logger

log = get_logger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# Hosts whose terms ask for slower polling than our default (see docs/sources.md).
HOST_RATE_OVERRIDES: dict[str, float] = {}


class RetryableHTTPError(Exception):
    def __init__(self, status: int, url: str, retry_after: float | None) -> None:
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.retry_after = retry_after


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    """Retry-After is either seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, dt.timestamp() - (now if now is not None else time.time()))


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, RetryableHTTPError | httpx.TransportError)


@dataclass
class Response:
    url: str
    status: int
    text: str
    from_cache: bool = False

    def json(self) -> Any:
        return json.loads(self.text)


class PoliteClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        limiter: RateLimiterRegistry | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.limiter = limiter or RateLimiterRegistry(
            self.settings.rate_limit_rps, HOST_RATE_OVERRIDES
        )
        self._client = httpx.Client(
            headers={"User-Agent": self.settings.user_agent, "Accept-Encoding": "gzip"},
            timeout=self.settings.http_timeout_s,
            follow_redirects=True,
            transport=transport,
        )
        self.cache_dir = (
            Path(self.settings.http_cache_dir) if self.settings.http_cache_dir else None
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256(url.encode()).hexdigest()[:32]
        return self.cache_dir / urlsplit(url).netloc / f"{key}.body"

    def _read_cache(self, path: Path | None) -> str | None:
        """Cached body if fresh and non-empty; an empty or unreadable file counts as a miss."""
        if path is None:
            return None
        try:
            if time.time() - path.stat().st_mtime >= self.settings.http_cache_ttl_s:
                return None
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return text or None

    @staticmethod
    def _write_cache(path: Path, text: str) -> None:
        """Write via temp file + fsync + rename, so a crash never leaves a truncated body."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".body")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, url: str, params: dict[str, Any] | None = None) -> Response:
        full_url = f"{url}?{urlencode(params, doseq=True)}" if params else url
        cache_path = self._cache_path(full_url)
        cached = self._read_cache(cache_path)
        if cached is not None:
            log.info("http_get", url=full_url, status=200, from_cache=True)
            return Response(full_url, 200, cached, from_cache=True)
        resp = self._get_with_retries(full_url)
        if cache_path is not None and resp.text:
            self._write_cache(cache_path, resp.text)
        return resp

    def _get_with_retries(self, url: str) -> Response:
        host = urlsplit(url).netloc

        def before_sleep(state: RetryCallState) -> None:
            exc = state.outcome.exception() if state.outcome else None
            log.warning(
                "http_retry",
                url=url,
                attempt=state.attempt_number,
                error=str(exc),
                next_sleep_s=round(state.upcoming_sleep, 2),
            )

        @retry(
            retry=retry_if_exception(_is_retryable),
            stop=stop_after_attempt(self.settings.http_max_attempts),
            wait=wait_exponential_jitter(
                multiplier=self.settings.http_backoff_s,
                max=120,
                jitter=self.settings.http_backoff_s,
            ),
            before_sleep=before_sleep,
            reraise=True,
        )
        def attempt() -> Response:
            bucket = self.limiter.for_host(host)
            waited = bucket.acquire()
            started = time.perf_counter()
            r = self._client.get(url)
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            log.info(
                "http_get",
                url=url,
                status=r.status_code,
                bytes=len(r.content),
                latency_ms=elapsed_ms,
                rate_wait_s=round(waited, 2),
            )
            if r.status_code in RETRY_STATUSES:
                retry_after = parse_retry_after(r.headers.get("Retry-After"))
                if retry_after:
                    bucket.block_for(retry_after)
                raise RetryableHTTPError(r.status_code, url, retry_after)
            r.raise_for_status()
            return Response(url, r.status_code, r.text)

        return attempt()
