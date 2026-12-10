"""Content-addressed local acquisition cache and bounded HTTP transport."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
import time
from typing import Any

import requests

from quantour.core.ingestion import TRANSIENT_HTTP_CODES


class ProviderError(RuntimeError):
    """Provider request or data failed. A transient failure can use a saved snapshot."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class Artifact:
    source_url: str
    sha256: str
    retrieved_at: str
    path: Path
    cache_status: str
    warning: str | None = None

    def read(self) -> bytes:
        return self.path.read_bytes()


@dataclass(frozen=True)
class Acquisition:
    provider: str
    dataset: str
    entity: str
    artifacts: tuple[Artifact, ...]
    records: list[dict[str, Any]]
    restricted: bool = False
    review_status: str = "needs_review"
    metadata: dict[str, Any] = field(default_factory=dict)


def json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")


def _atomic_write(path: Path, content: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class ProviderCache:
    """Immutable payloads with per-request pointers. Each refresh retains the prior bytes."""

    def __init__(self, root: Path | str | None = None) -> None:
        if root is None:
            from quantour.ops.paths import resolve_data_root

            self.root = resolve_data_root() / "provider_cache"
        else:
            self.root = Path(root)

    def acquire(
        self,
        provider: str,
        key: dict[str, Any],
        source_url: str,
        loader: Callable[[], bytes],
        validate: Callable[[bytes], Any],
        *,
        offline: bool = False,
        refresh: bool = False,
    ) -> Artifact:
        if offline and refresh:
            raise ValueError("Offline mode and refresh cannot be combined.")
        request_id = sha256(json_bytes(key)).hexdigest()
        directory = self.root / provider
        pointer = directory / f"{request_id}.json"
        cached = None
        if pointer.is_file():
            try:
                meta = json.loads(pointer.read_bytes())
                digest = meta["sha256"]
                if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                    raise ValueError("Invalid cache digest.")
                payload_path = directory / digest
                payload = payload_path.read_bytes()
                if sha256(payload).hexdigest() != digest:
                    raise ValueError("Cache checksum mismatch.")
                validate(payload)
                cached = Artifact(meta["source_url"], digest, meta["retrieved_at"], payload_path, "cached")
            except (OSError, KeyError, TypeError, ValueError, ProviderError) as exc:
                if offline:
                    raise ProviderError(f"{provider} cache entry is invalid: {exc}") from exc
        if cached and not refresh:
            return cached
        if offline:
            raise ProviderError(f"No cached {provider} snapshot for {key}.")

        try:
            payload = loader()
            validate(payload)
        except ProviderError as exc:
            if cached and exc.transient:
                return Artifact(cached.source_url, cached.sha256, cached.retrieved_at,
                                cached.path, "stale", str(exc))
            raise
        except ValueError as exc:
            raise ProviderError(f"Invalid {provider} response: {exc}") from exc

        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        digest = sha256(payload).hexdigest()
        path = directory / digest
        _atomic_write(path, payload)
        retrieved_at = datetime.now(timezone.utc).isoformat()
        _atomic_write(pointer, json_bytes({
            "request": key, "source_url": source_url, "sha256": digest, "retrieved_at": retrieved_at,
        }))
        return Artifact(source_url, digest, retrieved_at, path, "acquired")


class HttpTransport:
    """Sequential requests with pacing, timeouts and bounded retries."""

    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session or requests.Session()
        self._next_request = 0.0
        self._pace_lock = Lock()

    def get(self, url: str, *, user_agent: str, accept: str = "application/json") -> bytes:
        for attempt in range(3):
            with self._pace_lock:
                delay = self._next_request - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                self._next_request = time.monotonic() + 0.25
            delay = 2 ** attempt
            try:
                with self.session.get(
                    url, headers={"User-Agent": user_agent, "Accept": accept},
                    timeout=(5, 25),
                    allow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status == 200:
                        return response.content
                    if status not in TRANSIENT_HTTP_CODES:
                        raise ProviderError(f"{url} returned HTTP {status}.")
                    error = f"{url} returned HTTP {status}."
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait = float(retry_after)
                        except ValueError:
                            try:
                                wait = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
                            except (TypeError, ValueError, OverflowError):
                                wait = 0
                        delay = max(delay, wait)
            except requests.RequestException as exc:
                error = f"{url}: {type(exc).__name__}."
            if attempt == 2 or delay > 30:
                raise ProviderError(error, transient=True)
            time.sleep(delay)
        raise AssertionError("Retry loop did not complete.")
