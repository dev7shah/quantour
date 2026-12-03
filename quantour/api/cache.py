"""Thread-safe, dataset-versioned in-memory cache for read-only API & catalog endpoints."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from threading import RLock
from typing import Any, TypeVar

T = TypeVar("T")


def database_file_fingerprint(db_path: str | Path | None) -> tuple[str, int, int] | None:
    """Return `(resolved_path, size_bytes, mtime_ns)` for safe cache invalidation on DB change."""
    if db_path is None:
        return None
    try:
        resolved = Path(db_path).expanduser().resolve()
        stat = resolved.stat()
        return (str(resolved), int(stat.st_size), int(stat.st_mtime_ns))
    except OSError:
        return None


class ReadonlyApiCache:
    """Bounded LRU cache keyed by DuckDB file fingerprint `(path, size, mtime_ns)`."""

    def __init__(self, maxsize: int = 256) -> None:
        self._maxsize = max(16, int(maxsize))
        self._lock = RLock()
        self._entries: OrderedDict[tuple[Any, ...], Any] = OrderedDict()

    def get_or_compute(
        self,
        *,
        db_path: str | Path | None,
        namespace: str,
        key: Any,
        builder: Callable[[], T],
    ) -> T:
        """Return cached result when DB file fingerprint matches, otherwise compute cleanly."""
        fp = database_file_fingerprint(db_path)
        if fp is None:
            return builder()

        full_key = (fp, namespace, key)
        with self._lock:
            if full_key in self._entries:
                self._entries.move_to_end(full_key)
                return self._entries[full_key]

        value = builder()

        with self._lock:
            self._entries[full_key] = value
            self._entries.move_to_end(full_key)
            while len(self._entries) > self._maxsize:
                self._entries.popitem(last=False)
        return value

    def get_or_compute_for_db(
        self,
        db: Any,
        *,
        namespace: str,
        key: Any,
        builder: Callable[[], T],
    ) -> T:
        """Cache result only for read-only DB handles, enforcing PermissionError otherwise."""
        if not getattr(db, "read_only", False):
            raise PermissionError(
                "Operation requires a strictly read-only database handle."
            )
        return self.get_or_compute(
            db_path=getattr(db, "db_path", None),
            namespace=namespace,
            key=key,
            builder=builder,
        )

    def clear(self) -> None:
        """Clear all cached read-only entries (intended for tests and resets)."""
        with self._lock:
            self._entries.clear()


_GLOBAL_RO_CACHE = ReadonlyApiCache(maxsize=256)


def get_ro_cache() -> ReadonlyApiCache:
    """Return the process-wide bounded read-only response cache."""
    return _GLOBAL_RO_CACHE


def clear_ro_cache() -> None:
    """Clear the process-wide read-only response cache."""
    _GLOBAL_RO_CACHE.clear()
