"""Shared HTTP, security, URL allowlist, timestamp, and retry helpers for corporate providers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
import hashlib
from pathlib import Path
import random
import re
import time
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

from quantour.corporate.models import (
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    EarningsCalendarEventRecord,
    CorporateDocumentRecord,
    CorporateEntitySpec,
    EarningsReleaseRecord,
    ProviderConfigSpec,
    ProviderHealthStatus,
)

IST = ZoneInfo("Asia/Kolkata")
MAX_DOWNLOAD_BYTES = 80 * 1024 * 1024
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class CorporateProviderError(RuntimeError):
    """Sanitized provider acquisition or parsing failure."""


class ProviderBlockedError(CorporateProviderError):
    """Raised when a remote endpoint blocks automated access (e.g. HTTP 403)."""

    def __init__(self, message: str, *, status_code: int = 403, provider_id: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider_id = provider_id


@dataclass(slots=True)
class ProviderFetchResult:
    """Normalized records returned by a single provider synchronization call."""

    provider_id: str
    announcements: list[CorporateAnnouncementRecord] = field(default_factory=list)
    actions: list[CorporateActionRecord] = field(default_factory=list)
    calendar: list[EarningsCalendarEventRecord] = field(default_factory=list)
    earnings_releases: list[EarningsReleaseRecord] = field(default_factory=list)
    documents: list[CorporateDocumentRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requests_made: int = 0
    health: ProviderHealthStatus | None = None
    succeeded_datasets: set[str] = field(default_factory=set)
    failed_datasets: set[str] = field(default_factory=set)
    dataset_errors: dict[str, str] = field(default_factory=dict)

    def mark_succeeded(self, dataset: str) -> None:
        self.succeeded_datasets.add(dataset)
        self.failed_datasets.discard(dataset)
        self.dataset_errors.pop(dataset, None)

    def mark_failed(self, dataset: str, error: str) -> None:
        self.failed_datasets.add(dataset)
        self.succeeded_datasets.discard(dataset)
        self.dataset_errors[dataset] = error


def make_stable_id(prefix: str, *parts: str) -> str:
    """Create a deterministic, collision-resistant identifier from normalized components."""
    payload = "|".join(str(p or "").strip() for p in parts)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{digest}"


def assert_allowed_url(url: str, allowed_hosts: list[str] | set[str]) -> str:
    """Validate scheme and enforce allowlisted hostname membership (blocks SSRF / local URLs)."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"https", "http"}:
        raise CorporateProviderError(f"Blocked unsupported URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise CorporateProviderError("Blocked URL with missing hostname.")
    normalized_allowed = {h.lower().lstrip("*.") for h in allowed_hosts if h}
    if not any(host == a or host.endswith(f".{a}") for a in normalized_allowed):
        raise CorporateProviderError(f"Blocked non-allowlisted host: {host}")
    return cleaned


def validate_xml_no_dtd(payload: bytes) -> None:
    """Reject XML/XBRL payloads carrying DOCTYPE/ENTITY declarations to block XXE attacks."""
    head = payload[:8192].decode("utf-8", errors="ignore").upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise CorporateProviderError("Rejected XML/XBRL payload containing DTD or ENTITY declaration.")


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_date_flexible(raw: Any) -> date | None:
    """Parse common Indian exchange, ISO, SEC, and Yahoo date formats."""
    if raw is None:
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    text = str(raw).strip()
    if not text or text in {"-", "--", "N/A", "NA", "null", "None"}:
        return None
    # Handle timestamps or date ranges by taking the first clean token when appropriate
    if "T" in text:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError:
            pass
    for fmt in (
        "%Y-%m-%d",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%Y/%m/%d",
        "%b %d, %Y",
        "%B %d, %Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%b-%y",
        "%d-%m-%Y %H:%M:%S",
        "%d-%b-%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    # Regex fallback for strings like "17-Oct-2026 16:42:10" or "2026-10-17T..."
    m = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", text)
    if m:
        try:
            return datetime.strptime(m.group(1), "%d-%b-%Y").date()
        except ValueError:
            pass
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m_iso:
        try:
            return datetime.strptime(m_iso.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    m_mon = re.search(r"([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", text)
    if m_mon:
        cleaned_mon = re.sub(r"\s+", " ", m_mon.group(1).replace(",", ", ")).strip()
        for mfmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(cleaned_mon, mfmt).date()
            except ValueError:
                continue
    return None


def parse_exchange_datetime(
    raw: Any,
    *,
    tz: ZoneInfo = IST,
    fallback_date: date | None = None,
) -> tuple[datetime, str]:
    """Parse provider timestamp into UTC datetime and ISO exchange-local string."""
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo else raw.replace(tzinfo=tz)
        local_dt = dt.astimezone(tz)
        return local_dt.astimezone(UTC), local_dt.isoformat()

    text = str(raw or "").strip()
    if text:
        if "T" in text:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=tz)
                local_dt = dt.astimezone(tz)
                return local_dt.astimezone(UTC), local_dt.isoformat()
            except ValueError:
                pass
        for fmt in (
            "%d-%b-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%d-%b-%Y %H:%M",
            "%d-%m-%Y %H:%M",
            "%Y-%m-%d %H:%M",
            "%d/%m/%Y %H:%M:%S",
        ):
            try:
                local_dt = datetime.strptime(text, fmt).replace(tzinfo=tz)
                return local_dt.astimezone(UTC), local_dt.isoformat()
            except ValueError:
                continue

    d = parse_date_flexible(raw) or fallback_date or datetime.now(tz).date()
    local_dt = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=tz)
    return local_dt.astimezone(UTC), local_dt.isoformat()


def default_cache_root() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "provider_cache" / "corporate"


class BaseCorporateProvider:
    """Base HTTP/rate-limit/allowlist helper for all Part 2 disclosure providers."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        session: requests.Session | None = None,
        cache_root: Path | None = None,
    ) -> None:
        self.config = config
        self.session = session or requests.Session()
        self.cache_root = cache_root or default_cache_root()
        self._last_request_ts = 0.0

    @property
    def provider_id(self) -> str:
        return self.config.provider_id

    def _throttle(self) -> None:
        if self.config.rate_limit_rps <= 0:
            return
        min_interval = 1.0 / self.config.rate_limit_rps
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self._last_request_ts = time.monotonic()

    def _request(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        allowed_hosts: list[str] | set[str] | None = None,
        allow_403: bool = False,
    ) -> requests.Response:
        hosts = allowed_hosts if allowed_hosts is not None else self.config.allowed_hosts
        safe_url = assert_allowed_url(url, hosts)
        attempts = max(1, int(self.config.max_retries))
        last_exc: Exception | None = None

        for attempt in range(attempts):
            self._throttle()
            try:
                resp = self.session.get(
                    safe_url,
                    headers=headers,
                    params=params,
                    timeout=self.config.timeout_seconds,
                    allow_redirects=True,
                )
                # Re-validate final redirect destination against allowlist
                if resp.url:
                    assert_allowed_url(resp.url, hosts)
                if resp.status_code == 403:
                    if allow_403:
                        return resp
                    raise ProviderBlockedError(
                        f"{self.provider_id} returned HTTP 403 Forbidden for {safe_url}",
                        status_code=403,
                        provider_id=self.provider_id,
                    )
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < attempts - 1:
                    delay = (0.75 * (2**attempt)) + random.uniform(0.0, 0.35)
                    time.sleep(delay)
                    continue
                resp.raise_for_status()
                return resp
            except ProviderBlockedError:
                raise
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < attempts - 1:
                    delay = (0.6 * (2**attempt)) + random.uniform(0.0, 0.25)
                    time.sleep(delay)
                    continue
        raise CorporateProviderError(
            f"{self.provider_id} request failed for {safe_url}: {type(last_exc).__name__}"
        ) from last_exc

    def download_bytes(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        allowed_hosts: list[str] | set[str] | None = None,
    ) -> tuple[bytes, str | None]:
        """Download binary/text attachment respecting allowlist and max size cap."""
        resp = self._request(url, headers=headers, allowed_hosts=allowed_hosts)
        raw = resp.content
        if len(raw) > MAX_DOWNLOAD_BYTES:
            raise CorporateProviderError(
                f"Downloaded payload exceeds {MAX_DOWNLOAD_BYTES} bytes limit for {url}"
            )
        return raw, resp.headers.get("Content-Type")

    def health_check(self) -> ProviderHealthStatus:
        """Check provider availability without fabricating success."""
        raise NotImplementedError

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> ProviderFetchResult:
        """Synchronize entity records within an optional date window."""
        raise NotImplementedError
