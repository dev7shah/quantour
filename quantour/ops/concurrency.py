"""Shared thread and cross-process DuckDB/SQLite locking and safe connection helpers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterator

import duckdb

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX path
    msvcrt = None  # type: ignore[assignment]

_THREAD_LOCKS: dict[str, threading.RLock] = {}
_LOCK_GUARD = threading.Lock()


def get_path_lock(db_path: Path | str) -> threading.RLock:
    """Return an in-process re-entrant lock keyed by canonical database path."""
    key = str(Path(db_path).expanduser().resolve())
    with _LOCK_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def advisory_file_lock(
    target_path: Path | str,
    *,
    exclusive: bool = True,
    timeout_seconds: float = 15.0,
) -> Iterator[None]:
    """Acquire an advisory sidecar file lock across OS processes with bounded wait."""
    resolved = Path(target_path).expanduser().resolve()
    lock_path = Path(f"{resolved}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.25, float(timeout_seconds))
    delay = 0.02

    with open(lock_path, "a+", encoding="utf-8") as fh:
        acquired = False
        while not acquired:
            try:
                if fcntl is not None:
                    mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                    fcntl.flock(fh.fileno(), mode | fcntl.LOCK_NB)
                    acquired = True
                elif msvcrt is not None:  # pragma: no cover
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    acquired = True
                else:  # pragma: no cover
                    acquired = True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting {timeout_seconds:.1f}s for lock on {resolved.name}."
                    )
                time.sleep(delay)
                delay = min(0.25, delay * 1.5)
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Unable to acquire cross-process lock on {resolved.name}: {exc}"
                    ) from exc
                time.sleep(delay)
                delay = min(0.25, delay * 1.5)
        try:
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                elif msvcrt is not None:  # pragma: no cover
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


def duckdb_connection_config(
    *, thread_limit: int | None = None, memory_limit: str | None = None,
) -> dict[str, Any]:
    """Use the same resource limits for connections to the same warehouse."""
    config: dict[str, Any] = {}
    if thread_limit is None:
        threads = os.environ.get("QUANTOUR_DUCKDB_THREADS")
        thread_limit = int(threads) if threads else None
    if thread_limit is not None and thread_limit > 0:
        config["threads"] = thread_limit
    if memory_limit is None:
        memory_limit = os.environ.get("QUANTOUR_DUCKDB_MEMORY_LIMIT")
    if memory_limit and memory_limit.strip():
        config["memory_limit"] = memory_limit.strip()
    return config


@contextmanager
def duckdb_connection(
    db_path: Path | str,
    *,
    read_only: bool = True,
    retries: int = 8,
    lock_timeout_seconds: float = 20.0,
    thread_limit: int | None = None,
    memory_limit: str | None = None,
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open a DuckDB connection safely under thread + cross-process locks and bounded retries.

    Writers take an exclusive sidecar flock and hold the DuckDB handle only for the bounded
    transaction. Readers take a shared flock (when the file already exists) so they wait cleanly
    until an active cross-process writer closes its DuckDB lock instead of failing immediately.
    """
    resolved = Path(db_path).expanduser().resolve()
    if not read_only:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    tlock = get_path_lock(resolved)
    config = duckdb_connection_config(thread_limit=thread_limit, memory_limit=memory_limit)

    with tlock:
        with advisory_file_lock(
            resolved,
            exclusive=not read_only,
            timeout_seconds=lock_timeout_seconds,
        ):
            last_exc: Exception | None = None
            conn: duckdb.DuckDBPyConnection | None = None
            attempts = max(1, int(retries))
            for attempt in range(attempts):
                try:
                    conn = duckdb.connect(str(resolved), read_only=read_only, config=config)
                    break
                except duckdb.IOException as exc:
                    last_exc = exc
                    msg = str(exc).lower()
                    if ("lock" in msg or "busy" in msg) and attempt + 1 < attempts:
                        time.sleep(0.08 * (attempt + 1))
                        continue
                    raise
            if conn is None:
                raise duckdb.IOException(str(last_exc or f"Failed to open DuckDB: {resolved}"))
            try:
                yield conn
            finally:
                try:
                    conn.close()
                except Exception:
                    pass


@dataclass(frozen=True)
class SQLiteBackupResult:
    """Outcome metadata from a hot SQLite online backup."""

    source_path: str
    backup_path: str
    size_bytes: int


def backup_sqlite_db(source_path: Path | str, destination_path: Path | str) -> SQLiteBackupResult:
    """Create a transactionally consistent copy of an active WAL SQLite database."""
    src_p = Path(source_path).expanduser().resolve()
    dst_p = Path(destination_path).expanduser().resolve()
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = dst_p.with_name(f".{dst_p.name}.tmp.{os.getpid()}")
    if tmp_p.exists():
        tmp_p.unlink()

    with get_path_lock(src_p):
        src_conn = sqlite3.connect(str(src_p), timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_p), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()
    os.replace(tmp_p, dst_p)
    return SQLiteBackupResult(
        source_path=str(src_p),
        backup_path=str(dst_p),
        size_bytes=dst_p.stat().st_size,
    )


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes via temp file and atomic rename on POSIX/Windows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
