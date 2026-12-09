"""Shared HTTP safety, retry/backoff, cooldown circuit-breaker, and failure classification."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import random
from typing import Literal
from urllib.parse import urlparse

FailureCategory = Literal[
    "network_failure",
    "timeout",
    "rate_limited",
    "auth_required",
    "access_restricted",
    "source_unavailable",
    "parser_failure",
    "schema_changed",
    "invalid_source_data",
    "validation_failure",
    "insufficient_coverage",
    "internal_error",
]

TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})
PERMANENT_ACCESS_STATUSES = frozenset({401, 403, 451})


def validate_allowed_url(
    url: str,
    allowed_hosts: frozenset[str],
    *,
    require_https: bool = True,
) -> str:
    """Verify URL scheme and enforce host allowlist to block SSRF or unapproved domains."""
    parsed = urlparse(str(url or "").strip())
    scheme = parsed.scheme.lower()
    if require_https and scheme != "https":
        raise ValueError(f"Disallowed non-HTTPS URL scheme for {url!r}")
    if not require_https and scheme not in {"http", "https"}:
        raise ValueError(f"Disallowed URL scheme for {url!r}")
    host = (parsed.hostname or "").lower()
    if not host or (allowed_hosts and host not in allowed_hosts):
        raise ValueError(f"URL host {host!r} is outside allowed hosts {sorted(allowed_hosts)}")
    return str(url)


def parse_retry_after_seconds(header_value: str | None, *, max_seconds: float = 120.0) -> float | None:
    """Parse HTTP Retry-After (integer seconds or IMF-fixdate) capped safely."""
    if not header_value:
        return None
    raw = str(header_value).strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, min(float(max_seconds), secs))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, min(float(max_seconds), delta))
    except Exception:
        return None


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 0.75,
    max_seconds: float = 30.0,
    retry_after_seconds: float | None = None,
    jitter_ratio: float = 0.25,
) -> float:
    """Compute bounded exponential backoff with optional jitter and Retry-After floor."""
    exp = min(float(max_seconds), float(base_seconds) * (2 ** max(0, int(attempt))))
    if jitter_ratio > 0:
        exp += random.uniform(0.0, exp * float(jitter_ratio))
    if retry_after_seconds is not None:
        exp = max(exp, min(float(max_seconds), float(retry_after_seconds)))
    return round(min(float(max_seconds), exp), 3)


def classify_failure(
    *,
    http_status: int | None = None,
    exception: BaseException | None = None,
    message: str | None = None,
) -> FailureCategory:
    """Map an HTTP status, exception, or error text into a canonical Quantour failure category."""
    low = f"{type(exception).__name__ if exception else ''} {exception or ''} {message or ''}".lower()
    if http_status == 429 or "rate limit" in low or "too many requests" in low:
        return "rate_limited"
    if http_status == 401 or "unauthorized" in low or "user_agent" in low or "api_key" in low or "credentials" in low:
        return "auth_required"
    if http_status in {403, 451} or "forbidden" in low or "captcha" in low or "blocked" in low or "waf" in low:
        return "access_restricted"
    if http_status in {404, 410, 502, 503, 504} or "unavailable" in low:
        return "source_unavailable"
    if isinstance(exception, TimeoutError) or "timeout" in low or "timed out" in low:
        return "timeout"
    if "schema" in low or "column" in low and "missing" in low:
        return "schema_changed"
    if "parse" in low or "xml" in low or "json" in low or "pdf" in low or "decode" in low:
        return "parser_failure"
    if "validation" in low or "quarantine" in low or "scope" in low:
        return "validation_failure"
    if "coverage" in low or "insufficient" in low:
        return "insufficient_coverage"
    if "connection" in low or "dns" in low or "ssl" in low or "http" in low or "network" in low:
        return "network_failure"
    return "internal_error"


def is_permanent_failure(category: FailureCategory) -> bool:
    """Return True when automatic tight retries should not keep hammering the source."""
    return category in {"auth_required", "access_restricted", "schema_changed"}
