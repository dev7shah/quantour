"""Structured secret-redacting rotating operational logging."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

from quantour.ops.paths import default_logs_dir

_SENSITIVE_KEY_PARTS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "private_key",
    "credential",
)

_SECRET_VALUE_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._-]+|AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z]{16,}|gh[pou]_[0-9A-Za-z]{16,})"
)


def sanitize_log_text(text: str, *, max_len: int = 800) -> str:
    """Redact credential tokens and truncate unbounded provider responses in logs."""
    cleaned = _SECRET_VALUE_RE.sub("[REDACTED]", str(text or ""))
    if len(cleaned) > max_len:
        return cleaned[: max_len - 15] + "...[truncated]"
    return cleaned


def sanitize_log_payload(value: Any) -> Any:
    """Recursively redact sensitive keys and credential patterns before structured emission."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            low = str(k).lower()
            if any(part in low for part in _SENSITIVE_KEY_PARTS):
                out[k] = "[REDACTED]"
            else:
                out[k] = sanitize_log_payload(v)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_log_payload(x) for x in value[:50]]
    if isinstance(value, str):
        return sanitize_log_text(value)
    return value


class StructuredOpsFormatter(logging.Formatter):
    """Emit compact JSON log records containing Quantour operational dimensions."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "component": getattr(record, "component", record.name),
            "event_type": getattr(record, "event_type", "log"),
            "message": sanitize_log_text(record.getMessage()),
        }
        for attr in ("provider", "job_id", "run_id", "dataset_version", "duration_seconds", "records_processed", "error_category"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        extra_meta = getattr(record, "ops_meta", None)
        if isinstance(extra_meta, dict) and extra_meta:
            payload["meta"] = sanitize_log_payload(extra_meta)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_ops_logger(
    *,
    name: str = "quantour.ops",
    log_dir: Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
    level: int = logging.INFO,
) -> logging.Logger:
    """Configure a rotating file (with permission-safe fallback) + stderr logger without duplicating handlers."""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    resolved_dir = (log_dir or default_logs_dir()).resolve()
    handler_added = False
    for cand_dir in (
        resolved_dir,
        Path(tempfile.gettempdir()) / f"quantour_logs_{os.getuid() if hasattr(os, 'getuid') else 'user'}",
    ):
        try:
            cand_dir.mkdir(parents=True, exist_ok=True)
            target_file = str(cand_dir / "quantour_ops.log")
            existing_files = {
                getattr(h, "baseFilename", None)
                for h in logger.handlers
                if isinstance(h, RotatingFileHandler)
            }
            if target_file in existing_files:
                handler_added = True
                break
            fh = RotatingFileHandler(
                target_file,
                maxBytes=max(65536, int(max_bytes)),
                backupCount=max(1, int(backup_count)),
                encoding="utf-8",
            )
            fh.setFormatter(StructuredOpsFormatter())
            logger.addHandler(fh)
            handler_added = True
            break
        except OSError:
            continue
    if not handler_added and not logger.handlers:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(StructuredOpsFormatter())
        logger.addHandler(sh)
    logger.propagate = False
    return logger


def log_ops_event(
    logger: logging.Logger,
    *,
    component: str,
    event_type: str,
    message: str,
    level: int = logging.INFO,
    provider: str | None = None,
    job_id: str | None = None,
    run_id: str | None = None,
    dataset_version: str | None = None,
    duration_seconds: float | None = None,
    records_processed: int | None = None,
    error_category: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    """Emit a structured operational event safely."""
    logger.log(
        level,
        message,
        extra={
            "component": component,
            "event_type": event_type,
            "provider": provider,
            "job_id": job_id,
            "run_id": run_id,
            "dataset_version": dataset_version,
            "duration_seconds": duration_seconds,
            "records_processed": records_processed,
            "error_category": error_category,
            "ops_meta": meta or {},
        },
    )
