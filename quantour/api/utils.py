"""Shared sanitization, parsing, and period utilities for Quantour API."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
import math
from pathlib import Path
import re
from typing import Any

import numpy as np
import pandas as pd

_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")


def is_missing_scalar(value: Any) -> bool:
    """Return True for None, Pandas NA/NaT, or NaN scalars."""
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, (dict, list, tuple, set, pd.DataFrame, pd.Series, np.ndarray)):
        return False
    try:
        res = pd.isna(value)
        return bool(res) if isinstance(res, (bool, np.bool_)) else False
    except (TypeError, ValueError):
        return False


def sanitize_json_value(value: Any) -> Any:
    """Recursively convert NaN/inf, NumPy scalars, Timestamps, and dataclasses to strict JSON values."""
    if is_missing_scalar(value):
        return None
    if is_dataclass(value) and not isinstance(value, type):
        return {k: sanitize_json_value(v) for k, v in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(k): sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_json_value(v) for v in value]
    if isinstance(value, set):
        return [sanitize_json_value(v) for v in sorted(value, key=str)]
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating, Decimal)):
        fval = float(value)
        if not math.isfinite(fval):
            return None
        return fval
    return value


def clean_str(value: Any, default: str | None = None) -> str | None:
    """Convert a scalar to stripped string or default when missing/blank."""
    if is_missing_scalar(value):
        return default
    text = str(value).strip()
    return text if text else default


def clean_req_str(value: Any, default: str = "") -> str:
    """Convert a scalar to a non-null string."""
    res = clean_str(value, default=default)
    return default if res is None else res


def clean_float(value: Any) -> float | None:
    """Convert numeric scalar to finite float or None."""
    if is_missing_scalar(value):
        return None
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return None
    return fval if math.isfinite(fval) else None


def clean_int(value: Any) -> int | None:
    """Convert numeric scalar to int or None."""
    if is_missing_scalar(value):
        return None
    try:
        if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def clean_iso_date(value: Any) -> str | None:
    """Convert a date or timestamp to YYYY-MM-DD ISO date string."""
    if is_missing_scalar(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if text else None


def clean_iso_datetime(value: Any) -> str | None:
    """Convert a timestamp or datetime to ISO-8601 string."""
    if is_missing_scalar(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    text = str(value).strip()
    return text if text else None


def parse_multi_value_param(values: Sequence[str] | None) -> list[str] | None:
    """Parse repeatable and/or comma-separated query params preserving order and uniqueness."""
    if not values:
        return None
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in values:
        for part in str(raw).split(","):
            clean = part.strip()
            if clean and clean not in seen:
                seen.add(clean)
                parsed.append(clean)
    return parsed or None


def parse_quarter_seq(period_id: str | None) -> int | None:
    """Parse canonical YYYY-Qn quarter strings into linear chronological integers."""
    if not period_id:
        return None
    match = _QUARTER_RE.match(period_id.strip())
    if not match:
        return None
    return int(match.group(1)) * 4 + int(match.group(2))


def period_in_range(period_id: str, period_range: str) -> bool:
    """Return True if `period_id` matches or falls chronologically inside `period_range`."""
    clean_pid = period_id.strip()
    clean_range = period_range.strip()
    if clean_pid == clean_range:
        return True
    if ".." in clean_range:
        parts = clean_range.split("..", 1)
        start_seq = parse_quarter_seq(parts[0])
        end_seq = parse_quarter_seq(parts[1])
        target_seq = parse_quarter_seq(clean_pid)
        if start_seq is not None and end_seq is not None and target_seq is not None:
            return start_seq <= target_seq <= end_seq
        return clean_pid in {parts[0].strip(), parts[1].strip()}
    if "->" in clean_range:
        parts = clean_range.split("->", 1)
        return clean_pid in {parts[0].strip(), parts[1].strip()}
    return False
