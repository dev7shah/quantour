"""Configuration settings for the Quantour FastAPI backend."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from quantour.core.public_bundle import (
    PUBLIC_CORPORATE_DB,
    PUBLIC_DB,
    PUBLIC_EVALUATION_DIR,
    PUBLIC_RAG_INDEX,
    PUBLIC_RAG_PROCESSED,
    PUBLIC_RAW_DIR,
    PUBLIC_REGULATORY_DB,
    PUBLIC_REGULATORY_RAG_INDEX,
    PUBLIC_REPORTS_DIR,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_RELATIVE_DB_PATH = Path("data/processed/quantour.duckdb")


def _resolve_repo_relative_path(raw_path: str | Path) -> Path:
    from quantour.ops.paths import resolve_data_root

    path = Path(raw_path)
    if path.is_absolute():
        return path
    norm = str(path).replace("\\", "/")
    if norm == "data" or norm.startswith("data/"):
        rel_parts = path.parts[1:]
        return (resolve_data_root().joinpath(*rel_parts)).resolve()
    if (_REPO_ROOT / "pyproject.toml").exists():
        return (_REPO_ROOT / path).resolve()
    return path.resolve()


class ApiSettings(BaseSettings):
    """Environment-driven API configuration with `QUANTOUR_` prefix."""

    model_config = SettingsConfigDict(
        env_prefix="QUANTOUR_",
        case_sensitive=False,
        extra="ignore",
    )

    db_path: Path = Field(
        default=_DEFAULT_RELATIVE_DB_PATH,
        description="Path to the read-only Quantour DuckDB analytics database.",
    )
    api_prefix: str = Field(
        default="/api/v1",
        description="URL prefix mounted for all versioned API routers.",
    )
    api_title: str = Field(
        default="Quantour Intelligence API",
        description="OpenAPI title for the Quantour read-only REST service.",
    )
    api_version: str = Field(
        default="0.1.0",
        description="Semantic version of the Quantour Intelligence API.",
    )
    host: str = Field(
        default="127.0.0.1",
        description="Bind host when serving with Uvicorn.",
    )
    port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        description="Bind port when serving with Uvicorn.",
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://127.0.0.1:3000", "http://localhost:3000"],
        description="Allowed CORS origins (comma-separated string or JSON list).",
    )
    log_level: str = Field(
        default="INFO",
        description="Logging verbosity level (DEBUG, INFO, WARNING, ERROR).",
    )
    environment: Literal["development", "production"] = Field(
        default="development",
        description="Runtime environment profile: development or production.",
    )
    deployment_mode: Literal["local", "public"] = Field(
        default="local",
        description="Operating mode: local (complete local workspace) or public (hosted read-only public deployment).",
    )
    allow_docker_bridge_loopback: bool = Field(
        default=False,
        description=(
            "Opt-in for local Docker Compose port-published deployments where host loopback requests arrive "
            "from the container's default bridge gateway; strictly disabled when deployment_mode=public "
            "and still requires loopback Host/Origin and zero proxy headers."
        ),
    )
    docker_bridge_gateway_ips: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Optional explicit container gateway IP allowlist (auto-detected from /proc/net/route inside containers).",
    )
    local_market_enabled: bool = Field(default=False, description="Enable personal market data on loopback in local mode.")
    deployment_policy: Literal["owner_full_data", "strict_licensing"] = Field(
        default="owner_full_data",
        description=(
            "Public warehouse eligibility policy: 'owner_full_data' (default, explicitly selected by project owner "
            "to serve full real dataset regardless of pending third-party redistribution reviews) or "
            "'strict_licensing' (optional fail-closed verified-public-domain filter)."
        ),
    )
    raw_dir: Path = Field(
        default=Path("data/raw"),
        description="Directory containing supplementary statistical raw workbooks (e.g., RBI WSS spreadsheets).",
    )
    structured_logs: bool = Field(
        default=False,
        description="Emit structured JSON log lines to stderr for container/Render aggregation.",
    )
    request_timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=120.0,
        description="Configured soft HTTP request timeout budget in seconds.",
    )
    public_snapshot_manifest_path: Path | None = Field(
        default=None,
        description="Path to the deployment manifest created by quantour build-public-bundle, required in public mode.",
    )

    # Phase 5: Server-side LLM & AI Analyst configuration (never exposed to web/)
    llm_provider: str = Field(
        default="auto",
        description="LLM provider selector: auto, disabled, mock, gemini, or groq.",
    )
    llm_model: str | None = Field(
        default=None,
        description="Optional override model name for the active LLM provider.",
    )
    gemini_api_key: str | None = Field(
        default=None,
        repr=False,
        description="Server-side Gemini API key (QUANTOUR_GEMINI_API_KEY).",
    )
    gemini_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta",
        description="Base URL for Gemini REST API.",
    )
    groq_api_key: str | None = Field(
        default=None,
        repr=False,
        description="Server-side Groq API key (QUANTOUR_GROQ_API_KEY).",
    )
    groq_base_url: str = Field(
        default="https://api.groq.com/openai/v1",
        description="Base URL for Groq OpenAI-compatible REST API.",
    )
    ollama_base_url: str = Field(
        default="http://127.0.0.1:11434",
        description="Optional local Ollama REST API base URL.",
    )
    llm_timeout_seconds: float = Field(
        default=15.0,
        ge=0.5,
        le=120.0,
        description="Per-call HTTP timeout for external LLM requests in seconds.",
    )
    llm_max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum bounded retries on transient 429/5xx LLM failures.",
    )
    llm_temperature: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Sampling temperature for structured LLM generation.",
    )
    llm_max_output_tokens: int = Field(
        default=900,
        ge=64,
        le=4096,
        description="Maximum tokens requested per structured LLM completion.",
    )
    analyst_rate_limit_rpm: int = Field(
        default=20,
        ge=1,
        le=600,
        description="Application-level requests-per-minute limit for AI Analyst.",
    )
    analyst_daily_llm_budget: int = Field(
        default=100,
        ge=0,
        le=10000,
        description="Maximum external LLM calls per day before deterministic fallback takes over.",
    )
    analyst_sql_timeout_seconds: float = Field(
        default=5.0,
        ge=0.1,
        le=60.0,
        description="Hard query timeout in seconds for constrained Text-to-SQL execution.",
    )
    analyst_sql_max_rows: int = Field(
        default=200,
        ge=1,
        le=1000,
        description="Maximum rows returned by constrained Text-to-SQL execution.",
    )
    analyst_sql_memory_limit: str = Field(
        default="128MB",
        description="DuckDB session memory_limit applied to isolated Text-to-SQL connections.",
    )
    analyst_sql_max_concurrency: int = Field(
        default=4,
        ge=1,
        le=16,
        description="Maximum concurrent isolated Text-to-SQL executions.",
    )

    # Phase 6: Document Intelligence & Hybrid RAG settings (offline index -> read-only runtime)
    rag_index_dir: Path = Field(
        default=Path("data/rag/index"),
        description="Directory containing versioned FAISS/BM25 retrieval index artifacts.",
    )
    rag_processed_dir: Path = Field(
        default=Path("data/rag/processed"),
        description="Directory storing extracted page-level document JSONs.",
    )
    rag_cache_dir: Path = Field(
        default=Path("data/rag/cache"),
        description="Persistent content-hash embedding cache directory.",
    )
    rag_retrieval_mode: str = Field(
        default="auto",
        description="Retrieval mode: auto (hybrid with bm25_only fallback), hybrid, vector_only, bm25_only, disabled.",
    )
    rag_embedding_backend: str = Field(
        default="sentence_transformers",
        description="Embedding backend: sentence_transformers, hashing, or disabled.",
    )
    rag_embedding_model: str = Field(
        default="BAAI/bge-small-en-v1.5",
        description="Default Sentence Transformers embedding model identifier.",
    )
    rag_embedding_device: str = Field(
        default="auto",
        description="Embedding inference device: auto, cpu, or cuda.",
    )
    rag_top_k: int = Field(
        default=6,
        ge=1,
        le=30,
        description="Default number of final fused passages returned per retrieval call.",
    )
    rag_bm25_candidates: int = Field(
        default=25,
        ge=1,
        le=200,
        description="Maximum lexical candidate pool retrieved from BM25 before RRF fusion.",
    )
    rag_vector_candidates: int = Field(
        default=25,
        ge=1,
        le=200,
        description="Maximum dense candidate pool retrieved from FAISS before RRF fusion.",
    )
    rag_rrf_k: int = Field(
        default=60,
        ge=1,
        le=200,
        description="Reciprocal Rank Fusion smoothing constant k.",
    )

    # Phase 7: Evaluation Lab read-only artifact paths
    evaluation_benchmark_path: Path = Field(
        default=Path("tests/data/golden_benchmark_v1.json"),
        description="Versioned golden benchmark JSON path.",
    )
    evaluation_results_path: Path = Field(
        default=Path("data/evaluation/phase7_benchmark_results.json"),
        description="Persisted read-only Phase 7 evaluation artifact served to the Evaluation Lab UI.",
    )

    # Phase 8: Automated Research Briefings & Report Studio
    reports_dir: Path = Field(
        default=Path("data/reports"),
        description="Directory containing bundled/pre-generated Phase 8 JSON report artifacts.",
    )
    reports_rate_limit_rpm: int = Field(
        default=12,
        ge=1,
        le=120,
        description="Requests-per-minute limit for report generation jobs.",
    )
    reports_max_sections: int = Field(
        default=13,
        ge=1,
        le=13,
        description="Maximum sections permitted per API report generation request.",
    )
    reports_generation_timeout_seconds: float = Field(
        default=30.0,
        ge=2.0,
        le=120.0,
        description="Configured soft timeout budget for API report orchestration.",
    )
    reports_allow_disk_save: bool = Field(
        default=False,
        description="Enable optional writing of generated report JSONs into reports_dir (disabled by default for free read-only hosts).",
    )
    regulatory_db_path: Path = Field(
        default=Path("data/provider_cache/regulatory_intelligence.duckdb"),
        description="Path to the Part 3 Regulatory & Macroeconomic DuckDB database.",
    )
    regulatory_rag_index_dir: Path = Field(
        default=Path("data/rag/regulatory_index"),
        description="Directory containing isolated Part 3 Regulatory BM25 RAG index artifacts.",
    )
    corporate_db_path: Path = Field(
        default=Path("data/provider_cache/corporate_intelligence.duckdb"),
        description="Path to the Part 2 Corporate Intelligence DuckDB database.",
    )
    corporate_rag_index_dir: Path = Field(
        default=Path("data/rag/corporate_index"),
        description="Directory containing isolated Part 2 Corporate BM25 RAG index artifacts.",
    )

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value: Any) -> str:
        raw = str(value or "auto").strip().lower()
        if raw not in {"auto", "disabled", "mock", "gemini", "groq", "ollama"}:
            raise ValueError(
                f"Unsupported llm_provider '{value}'. Allowed: auto, disabled, mock, gemini, groq, or ollama."
            )
        return raw

    @field_validator("gemini_api_key", "groq_api_key", "llm_model", mode="before")
    @classmethod
    def _strip_optional_secret_or_str(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned if cleaned else None

    @field_validator(
        "db_path",
        "rag_index_dir",
        "rag_processed_dir",
        "rag_cache_dir",
        "raw_dir",
        "evaluation_benchmark_path",
        "evaluation_results_path",
        "reports_dir",
        "regulatory_db_path",
        "regulatory_rag_index_dir",
        "corporate_db_path",
        "corporate_rag_index_dir",
        mode="before",
    )
    @classmethod
    def _validate_db_path(cls, value: Any, info: Any) -> Path:
        defaults = {
            "db_path": _DEFAULT_RELATIVE_DB_PATH,
            "rag_index_dir": Path("data/rag/index"),
            "rag_processed_dir": Path("data/rag/processed"),
            "rag_cache_dir": Path("data/rag/cache"),
            "raw_dir": Path("data/raw"),
            "evaluation_benchmark_path": Path("tests/data/golden_benchmark_v1.json"),
            "evaluation_results_path": Path("data/evaluation/phase7_benchmark_results.json"),
            "reports_dir": Path("data/reports"),
            "regulatory_db_path": Path("data/provider_cache/regulatory_intelligence.duckdb"),
            "regulatory_rag_index_dir": Path("data/rag/regulatory_index"),
            "corporate_db_path": Path("data/provider_cache/corporate_intelligence.duckdb"),
            "corporate_rag_index_dir": Path("data/rag/corporate_index"),
        }
        if value is None or (isinstance(value, str) and not value.strip()):
            return _resolve_repo_relative_path(defaults[info.field_name])
        return _resolve_repo_relative_path(value)

    @field_validator("rag_retrieval_mode", mode="before")
    @classmethod
    def _normalize_rag_mode(cls, value: Any) -> str:
        raw = str(value or "auto").strip().lower()
        if raw not in {"auto", "hybrid", "vector_only", "bm25_only", "disabled"}:
            raise ValueError(
                f"Unsupported rag_retrieval_mode '{value}'. Allowed: auto, hybrid, vector_only, bm25_only, disabled."
            )
        return raw

    @field_validator("rag_embedding_backend", mode="before")
    @classmethod
    def _normalize_rag_backend(cls, value: Any) -> str:
        raw = str(value or "sentence_transformers").strip().lower()
        if raw not in {"sentence_transformers", "hashing", "disabled"}:
            raise ValueError(
                f"Unsupported rag_embedding_backend '{value}'. Allowed: sentence_transformers, hashing, disabled."
            )
        return raw

    @field_validator("rag_embedding_device", mode="before")
    @classmethod
    def _normalize_rag_device(cls, value: Any) -> str:
        raw = str(value or "auto").strip().lower()
        if raw not in {"auto", "cpu", "cuda"}:
            raise ValueError(
                f"Unsupported rag_embedding_device '{value}'. Allowed: auto, cpu, or cuda."
            )
        return raw

    @field_validator("api_prefix", mode="before")
    @classmethod
    def _normalize_api_prefix(cls, value: Any) -> str:
        raw = str(value or "/api/v1").strip()
        if not raw or raw == "/":
            return ""
        if not raw.startswith("/"):
            raw = "/" + raw
        return raw.rstrip("/")

    @field_validator("cors_origins", "docker_bridge_gateway_ips", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any, info: Any) -> list[str]:
        if value is None:
            return ["http://127.0.0.1:3000", "http://localhost:3000"] if info.field_name == "cors_origins" else []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in stripped.split(",") if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError(f"{info.field_name} must be a list of strings or a comma-separated string.")

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> str:
        level = str(value or "INFO").strip().upper()
        if level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError(f"Unsupported log_level: {level}")
        return level

    @field_validator("environment", "deployment_mode", "deployment_policy", mode="before")
    @classmethod
    def _normalize_profile_modes(cls, value: Any, info: Any) -> str:
        defaults = {
            "environment": "development",
            "deployment_mode": "local",
            "deployment_policy": "owner_full_data",
        }
        return str(value or defaults[info.field_name]).strip().lower()

    @field_validator("public_snapshot_manifest_path", mode="before")
    @classmethod
    def _normalize_optional_manifest(cls, value: Any) -> Path | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return _resolve_repo_relative_path(value)

    @model_validator(mode="after")
    def _enforce_profile_safety(self) -> ApiSettings:
        if self.environment == "production" and "*" in self.cors_origins:
            raise ValueError(
                "Wildcard CORS origin '*' is forbidden when QUANTOUR_ENVIRONMENT=production."
            )
        if self.deployment_mode == "public":
            self.allow_docker_bridge_loopback = False
            self.docker_bridge_gateway_ips = []
            self.reports_allow_disk_save = False
            if self.rag_retrieval_mode != "disabled":
                self.rag_retrieval_mode = "bm25_only"
            self.rag_embedding_backend = "disabled"
            if self.public_snapshot_manifest_path is not None:
                root = self.public_snapshot_manifest_path.parent.resolve()
                if "db_path" not in self.model_fields_set:
                    self.db_path = root / PUBLIC_DB
                if "rag_index_dir" not in self.model_fields_set:
                    self.rag_index_dir = root / PUBLIC_RAG_INDEX
                self.rag_processed_dir = root / PUBLIC_RAG_PROCESSED
                if "raw_dir" not in self.model_fields_set:
                    self.raw_dir = (
                        root / PUBLIC_RAW_DIR
                        if self.deployment_policy == "owner_full_data"
                        else root / "_public_no_raw"
                    )
                if "reports_dir" not in self.model_fields_set:
                    self.reports_dir = root / PUBLIC_REPORTS_DIR
                if "evaluation_benchmark_path" not in self.model_fields_set:
                    self.evaluation_benchmark_path = root / PUBLIC_EVALUATION_DIR / "golden_benchmark_v1.json"
                if "evaluation_results_path" not in self.model_fields_set:
                    self.evaluation_results_path = root / PUBLIC_EVALUATION_DIR / "phase7_benchmark_results.json"
                if "regulatory_db_path" not in self.model_fields_set:
                    self.regulatory_db_path = root / PUBLIC_REGULATORY_DB
                if "regulatory_rag_index_dir" not in self.model_fields_set:
                    self.regulatory_rag_index_dir = root / PUBLIC_REGULATORY_RAG_INDEX
                if "corporate_db_path" not in self.model_fields_set:
                    self.corporate_db_path = (
                        root / PUBLIC_CORPORATE_DB
                        if self.deployment_policy == "owner_full_data"
                        else root / "_public_no_corporate.duckdb"
                    )
                if "corporate_rag_index_dir" not in self.model_fields_set:
                    self.corporate_rag_index_dir = root / "_public_no_corporate_rag"
            else:
                if "raw_dir" not in self.model_fields_set and self.deployment_policy == "strict_licensing":
                    self.raw_dir = self.db_path.parent / "_public_no_raw"
                if "regulatory_db_path" not in self.model_fields_set:
                    self.regulatory_db_path = self.db_path.parent / "_public_no_regulatory.duckdb"
                if "regulatory_rag_index_dir" not in self.model_fields_set:
                    self.regulatory_rag_index_dir = self.db_path.parent / "_public_no_regulatory_rag"
                if "corporate_db_path" not in self.model_fields_set and self.deployment_policy == "strict_licensing":
                    self.corporate_db_path = self.db_path.parent / "_public_no_corporate.duckdb"
                if "corporate_rag_index_dir" not in self.model_fields_set:
                    self.corporate_rag_index_dir = self.db_path.parent / "_public_no_corporate_rag"
            if self.environment == "production" and "structured_logs" not in self.model_fields_set:
                self.structured_logs = True
            if self.environment == "production":
                self.llm_provider = "disabled"
        return self


@lru_cache
def get_settings() -> ApiSettings:
    """Return cached API settings resolved from environment variables."""
    return ApiSettings()
