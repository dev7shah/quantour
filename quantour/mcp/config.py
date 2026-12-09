"""Read-only configuration, input hygiene, and redaction helpers for Quantour MCP."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from quantour.api.utils import sanitize_json_value
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH, open_analytics_db
from quantour.ops.paths import default_rag_index_dir, default_rag_processed_dir

DEFAULT_RAG_INDEX_DIR = default_rag_index_dir()
DEFAULT_RAG_PROCESSED_DIR = default_rag_processed_dir()

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_SENSITIVE_KEY_TOKENS = ("api_key", "secret", "token", "password", "credential", "private_key")
_PATH_REDACT_KEYS = frozenset({"local_path", "file_path", "filepath", "disk_path", "root_path"})


def configure_stdio_runtime_env() -> None:
    """Suppress noisy third-party progress bars or tokenizer forks on stdout during stdio transport."""
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")


def validate_identifier(value: str, *, field_name: str) -> str:
    """Reject empty, whitespace-padded, path-traversal, or control characters in domain IDs."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"{field_name} must not be empty.")
    if ".." in raw or "/" in raw or "\\" in raw or "\x00" in raw:
        raise ValueError(f"{field_name} contains disallowed path or control characters.")
    if not _SAFE_ID_RE.match(raw):
        raise ValueError(
            f"{field_name} '{raw}' must contain only alphanumerics, '.', '_', ':', or '-' (max 96 chars)."
        )
    return raw


def redact_sensitive_fields(payload: Any) -> Any:
    """Sanitize finite floats and strip host filesystem paths or credential-like keys recursively."""
    cleaned = sanitize_json_value(payload)
    if isinstance(cleaned, dict):
        out: dict[str, Any] = {}
        for key, value in cleaned.items():
            low = str(key).lower()
            if low in _PATH_REDACT_KEYS or any(tok in low for tok in _SENSITIVE_KEY_TOKENS):
                continue
            out[key] = redact_sensitive_fields(value)
        return out
    if isinstance(cleaned, list):
        return [redact_sensitive_fields(item) for item in cleaned]
    return cleaned


class QuantourMCPConfig(BaseModel):
    """Runtime settings for the Quantour read-only Phase 10 MCP server."""

    model_config = ConfigDict(extra="forbid")

    server_name: str = "quantour-financial-intelligence"
    server_version: str = "0.1.0"
    db_path: Path = Field(default=DEFAULT_DB_PATH)
    rag_index_dir: Path = Field(default=DEFAULT_RAG_INDEX_DIR)
    rag_processed_dir: Path = Field(default=DEFAULT_RAG_PROCESSED_DIR)
    rag_retrieval_mode: Literal["auto", "hybrid", "bm25_only", "disabled"] = "auto"
    rag_embedding_backend: Literal["auto", "sentence_transformers", "hash", "disabled"] = "sentence_transformers"
    rag_embedding_model: str = "BAAI/bge-small-en-v1.5"
    rag_embedding_device: Literal["auto", "cpu", "cuda"] = "cpu"
    market_db_path: Path | None = None
    corporate_db_path: Path | None = None
    corporate_index_dir: Path | None = None
    regulatory_db_path: Path | None = None
    regulatory_rag_dir: Path | None = None
    ops_db_path: Path | None = None
    max_result_rows: int = Field(default=100, ge=1, le=250)
    max_passages: int = Field(default=10, ge=1, le=12)
    allow_live_llm: Literal[False] = False

    @field_validator(
        "market_db_path",
        "corporate_db_path",
        "corporate_index_dir",
        "regulatory_db_path",
        "regulatory_rag_dir",
        "ops_db_path",
        mode="before",
    )
    @classmethod
    def _coerce_optional_path(cls, value: Any) -> Path | None:
        if value is None:
            return None
        raw = str(value).strip()
        if not raw:
            return None
        if "\x00" in raw:
            raise ValueError("Configured storage path must not contain null bytes.")
        return Path(raw)

    @field_validator("db_path", "rag_index_dir", "rag_processed_dir", mode="before")
    @classmethod
    def _coerce_path(cls, value: Any) -> Path:
        raw = str(value or "").strip()
        if not raw or "\x00" in raw:
            raise ValueError("Configured storage path must be a non-empty path without null bytes.")
        return Path(raw)

    def open_ro_db(self) -> QuantourDatabase:
        """Open the analytical DuckDB warehouse strictly in read-only mode."""
        return open_analytics_db(self.db_path)
