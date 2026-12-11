"""Shared thread and cross-process DuckDB/SQLite locking and safe connection helpers."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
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
_DUCKDB_COORDINATORS: dict[str, "_ProcessDuckDBCoordinator"] = {}
_READ_SLOT_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_READ_SLOT_TLS = threading.local()
_DEFAULT_READ_CONCURRENCY = 2


def is_process_alive(pid: int) -> bool:
    """Return True if a process ID currently exists across POSIX and Windows."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - Windows handle probe
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            process_query_limited_information = 0x1000
            handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == 259  # STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False


def _open_sidecar_flock(
    resolved: Path,
    *,
    exclusive: bool,
    timeout_seconds: float,
) -> Any | None:
    """Open and lock a sidecar `.lock` handle across processes (returns None on EROFS read-only mounts)."""
    lock_path = Path(f"{resolved}.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh_probe = open(lock_path, "a+", encoding="utf-8")
    except OSError as exc:
        if not exclusive and exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            if lock_path.is_file():
                try:
                    fh_probe = open(lock_path, "r", encoding="utf-8")
                except OSError:
                    return None
            else:
                return None
        else:
            raise

    deadline = time.monotonic() + max(0.25, float(timeout_seconds))
    delay = 0.02
    while True:
        try:
            if fcntl is not None:
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(fh_probe.fileno(), mode | fcntl.LOCK_NB)
                return fh_probe
            if msvcrt is not None:  # pragma: no cover
                fh_probe.seek(0)
                msvcrt.locking(fh_probe.fileno(), msvcrt.LK_NBLCK, 1)
                return fh_probe
            return fh_probe  # pragma: no cover
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh_probe.close()
                raise TimeoutError(
                    f"Timed out waiting {timeout_seconds:.1f}s for lock on {resolved.name}."
                )
            time.sleep(delay)
            delay = min(0.25, delay * 1.5)
        except OSError as exc:
            if time.monotonic() >= deadline:
                fh_probe.close()
                raise TimeoutError(
                    f"Unable to acquire cross-process lock on {resolved.name}: {exc}"
                ) from exc
            time.sleep(delay)
            delay = min(0.25, delay * 1.5)


def _close_sidecar_flock(fh: Any | None) -> None:
    if fh is None:
        return
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:  # pragma: no cover
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        try:
            fh.close()
        except OSError:
            pass


class _ProcessDuckDBCoordinator:
    """Coordinate concurrent in-process readers, exclusive writers, and refcounted sidecar OS flocks."""

    def __init__(self, resolved_path: Path) -> None:
        self.resolved_path = resolved_path
        self._cond = threading.Condition()
        self._readers = 0
        self._writer = False
        self._writer_depth = 0
        self._writers_waiting = 0
        self._writer_thread: int | None = None
        self._reader_threads: dict[int, int] = {}
        self._os_fh: Any = None
        self._os_refcount = 0
        self._transitioning = False

    def acquire(self, *, exclusive: bool, timeout_seconds: float) -> int:
        tid = threading.get_ident()
        deadline = time.monotonic() + max(0.25, float(timeout_seconds))
        need_os_lock = False
        with self._cond:
            if exclusive:
                if self._writer and self._writer_thread == tid:
                    self._writer_depth += 1
                    self._os_refcount += 1
                    return tid
                if self._reader_threads.get(tid, 0) > 0:
                    raise duckdb.IOException(
                        f"Cannot upgrade read-only DuckDB lock to exclusive within the same thread for {self.resolved_path.name}."
                    )
                self._writers_waiting += 1
                try:
                    while self._transitioning or self._writer or self._readers > 0:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(
                                f"Timed out waiting {timeout_seconds:.1f}s for in-process write lock on {self.resolved_path.name}."
                            )
                        self._cond.wait(timeout=min(remaining, 0.5))
                    self._transitioning = True
                    need_os_lock = True
                finally:
                    self._writers_waiting -= 1
                    if not need_os_lock:
                        self._cond.notify_all()
            else:
                if self._writer and self._writer_thread == tid:
                    raise duckdb.IOException(
                        f"Cannot open read-only DuckDB lock while same thread holds write lock for {self.resolved_path.name}."
                    )
                while self._transitioning or self._writer or (
                    self._writers_waiting > 0 and tid not in self._reader_threads
                ):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timed out waiting {timeout_seconds:.1f}s for in-process read lock on {self.resolved_path.name}."
                        )
                    self._cond.wait(timeout=min(remaining, 0.5))
                if self._os_refcount > 0:
                    self._readers += 1
                    self._os_refcount += 1
                    self._reader_threads[tid] = self._reader_threads.get(tid, 0) + 1
                    return tid
                self._transitioning = True
                need_os_lock = True

        fh: Any | None = None
        try:
            rem_os = max(0.25, deadline - time.monotonic())
            fh = _open_sidecar_flock(self.resolved_path, exclusive=exclusive, timeout_seconds=rem_os)
            with self._cond:
                self._os_fh = fh
                if exclusive:
                    self._writer = True
                    self._writer_depth = 1
                    self._writer_thread = tid
                else:
                    self._readers += 1
                    self._reader_threads[tid] = self._reader_threads.get(tid, 0) + 1
                self._os_refcount = 1
                self._transitioning = False
                self._cond.notify_all()
                return tid
        except BaseException:
            if fh is not None:
                _close_sidecar_flock(fh)
            with self._cond:
                self._transitioning = False
                self._cond.notify_all()
            raise

    def release(self, *, exclusive: bool, owner_tid: int) -> None:
        fh_to_close: Any = None
        with self._cond:
            if exclusive:
                if self._writer_depth > 0:
                    self._writer_depth -= 1
                    self._os_refcount = max(0, self._os_refcount - 1)
                    if self._writer_depth == 0:
                        self._writer = False
                        self._writer_thread = None
            else:
                if self._readers > 0:
                    self._readers -= 1
                cur = self._reader_threads.get(owner_tid, 0)
                if cur <= 1:
                    self._reader_threads.pop(owner_tid, None)
                else:
                    self._reader_threads[owner_tid] = cur - 1
                self._os_refcount = max(0, self._os_refcount - 1)
            if self._os_refcount == 0 and self._os_fh is not None:
                fh_to_close = self._os_fh
                self._os_fh = None
            self._cond.notify_all()
        if fh_to_close is not None:
            _close_sidecar_flock(fh_to_close)


def _get_duckdb_coordinator(resolved: Path) -> _ProcessDuckDBCoordinator:
    key = str(resolved)
    with _LOCK_GUARD:
        coord = _DUCKDB_COORDINATORS.get(key)
        if coord is None:
            coord = _ProcessDuckDBCoordinator(resolved)
            _DUCKDB_COORDINATORS[key] = coord
        return coord


@contextmanager
def process_duckdb_lock(
    target_path: Path | str,
    *,
    exclusive: bool = True,
    timeout_seconds: float = 15.0,
) -> Iterator[None]:
    """Acquire shared-read / exclusive-write in-process and cross-process locks cleanly across threads."""
    resolved = Path(target_path).expanduser().resolve()
    coord = _get_duckdb_coordinator(resolved)
    owner_tid = coord.acquire(exclusive=exclusive, timeout_seconds=timeout_seconds)
    try:
        yield
    finally:
        coord.release(exclusive=exclusive, owner_tid=owner_tid)


@contextmanager
def scheduler_single_instance_lock(lock_path: Path | str) -> Iterator[None]:
    """Enforce a non-blocking exclusive process lock so duplicate schedulers cannot run concurrently."""
    lp = Path(lock_path).expanduser().resolve()
    lp.parent.mkdir(parents=True, exist_ok=True)
    with open(lp, "a+", encoding="utf-8") as fh:
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            elif msvcrt is not None:  # pragma: no cover
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError(f"Another QuantourScheduler instance already holds {lp.name}.") from exc
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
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
    open_mode = "a+"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh_probe = open(lock_path, open_mode, encoding="utf-8")
    except OSError as exc:
        if not exclusive and exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            if lock_path.is_file():
                try:
                    fh_probe = open(lock_path, "r", encoding="utf-8")
                except OSError:
                    yield
                    return
            else:
                # Read-only mount/filesystem with no writer lock file: allow concurrent read-only access safely.
                yield
                return
        else:
            raise

    with fh_probe as fh:
        deadline = time.monotonic() + max(0.25, float(timeout_seconds))
        delay = 0.02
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


def _get_read_slot_semaphore(
    resolved: Path, max_concurrent: int = _DEFAULT_READ_CONCURRENCY
) -> threading.BoundedSemaphore:
    key = str(resolved)
    with _LOCK_GUARD:
        sem = _READ_SLOT_SEMAPHORES.get(key)
        if sem is None:
            sem = threading.BoundedSemaphore(max(1, int(max_concurrent)))
            _READ_SLOT_SEMAPHORES[key] = sem
        return sem


@contextmanager
def duckdb_read_slot(
    target_path: Path | str,
    *,
    max_concurrent: int = _DEFAULT_READ_CONCURRENCY,
    timeout_seconds: float = 20.0,
) -> Iterator[None]:
    """Bound concurrent in-process read-only DuckDB queries per database file cleanly and re-entrantly."""
    resolved = Path(target_path).expanduser().resolve()
    key = str(resolved)
    depths: dict[str, int] | None = getattr(_READ_SLOT_TLS, "depths", None)
    if depths is None:
        depths = {}
        _READ_SLOT_TLS.depths = depths
    cur = depths.get(key, 0)
    if cur > 0:
        depths[key] = cur + 1
        try:
            yield
        finally:
            remaining_depth = depths.get(key, 1) - 1
            if remaining_depth <= 0:
                depths.pop(key, None)
            else:
                depths[key] = remaining_depth
        return

    sem = _get_read_slot_semaphore(resolved, max_concurrent=max_concurrent)
    if not sem.acquire(timeout=max(0.25, float(timeout_seconds))):
        raise TimeoutError(
            f"Timed out waiting {timeout_seconds:.1f}s for read slot on {resolved.name}."
        )
    depths[key] = 1
    try:
        yield
    finally:
        depths.pop(key, None)
        sem.release()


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
    transaction. Readers acquire a per-DB bounded read slot and shared flock so concurrent
    requests stay inside strict memory budgets while waiting cleanly on cross-process writers.
    """
    resolved = Path(db_path).expanduser().resolve()
    if not read_only:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    config = duckdb_connection_config(thread_limit=thread_limit, memory_limit=memory_limit)

    stack = ExitStack()
    try:
        if read_only:
            stack.enter_context(duckdb_read_slot(resolved, timeout_seconds=lock_timeout_seconds))
        stack.enter_context(
            process_duckdb_lock(
                resolved,
                exclusive=not read_only,
                timeout_seconds=lock_timeout_seconds,
            )
        )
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
    finally:
        stack.close()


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
