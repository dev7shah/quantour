"""Centralized user-configurable acquisition, scheduling, retention, and resource profiles."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from quantour.ops.paths import default_ops_config_path, default_writable_ops_config_path

OpsProfileName = Literal[
    "full",
    "lightweight",
    "market_only",
    "corporate_only",
    "regulatory_only",
    "offline",
]

ALL_CATEGORIES = (
    "market",
    "corporate",
    "regulatory",
    "fundamentals",
    "documents",
    "analytics",
    "bundles",
)


class IntervalConfig(BaseModel):
    """Cadence configuration (seconds) for source-aware automated scheduling."""

    model_config = ConfigDict(extra="forbid")

    market_quote_open_seconds: int = Field(default=45, ge=15, le=3600)
    market_candle_open_seconds: int = Field(default=300, ge=60, le=7200)
    market_eod_close_seconds: int = Field(default=3600, ge=300, le=86400)
    corporate_open_seconds: int = Field(default=900, ge=120, le=86400)
    corporate_offhours_seconds: int = Field(default=14400, ge=600, le=86400)
    earnings_window_seconds: int = Field(default=300, ge=60, le=3600)
    corporate_actions_seconds: int = Field(default=21600, ge=900, le=86400)
    regulatory_fx_seconds: int = Field(default=3600, ge=600, le=86400)
    regulatory_liquidity_seconds: int = Field(default=7200, ge=600, le=86400)
    regulatory_weekly_seconds: int = Field(default=21600, ge=1800, le=172800)
    regulatory_monthly_seconds: int = Field(default=43200, ge=3600, le=604800)
    documents_processing_seconds: int = Field(default=1800, ge=120, le=86400)
    freshness_audit_seconds: int = Field(default=900, ge=60, le=86400)


class BackfillWindowConfig(BaseModel):
    """Default bounded backfill horizons by intelligence domain."""

    model_config = ConfigDict(extra="forbid")

    market_years: int = Field(default=5, ge=1, le=15)
    corporate_months: int = Field(default=24, ge=3, le=120)
    fx_years: int = Field(default=5, ge=1, le=20)
    telecom_months: int = Field(default=36, ge=6, le=120)


class RetentionPolicyConfig(BaseModel):
    """Configurable retention bounds for raw caches vs preserved audit records."""

    model_config = ConfigDict(extra="forbid")

    raw_ticks_days: int = Field(default=7, ge=1, le=365)
    intraday_candles_days: int = Field(default=30, ge=1, le=3650)
    daily_candles_days: int = Field(default=3650, ge=30, le=18250)
    cached_quotes_days: int = Field(default=7, ge=1, le=90)
    raw_provider_payloads_days: int = Field(default=30, ge=1, le=365)
    failed_artifacts_days: int = Field(default=14, ge=1, le=180)
    logs_days: int = Field(default=30, ge=1, le=365)
    superseded_indexes_keep: int = Field(default=2, ge=1, le=10)
    bundles_keep: int = Field(default=3, ge=1, le=20)


class QuantourOpsConfig(BaseModel):
    """Top-level user-editable acquisition, scheduling, RAG, and resource settings."""

    model_config = ConfigDict(extra="forbid")

    profile: OpsProfileName = "lightweight"
    timezone: str = "Asia/Kolkata"
    enabled_categories: list[str] = Field(
        default_factory=lambda: ["market", "corporate", "regulatory", "fundamentals", "documents", "analytics"]
    )
    enabled_providers: list[str] = Field(
        default_factory=lambda: [
            "yahoo_finance_market",
            "nse_corporate",
            "official_ir",
            "sec_edgar",
            "yahoo_actions",
            "rbi_fx",
            "rbi_policy",
            "rbi_liquidity",
            "rbi_yields",
            "rbi_banking",
            "rbi_sectoral",
            "rbi_macro",
            "trai_monthly",
            "trai_qpir",
            "manual_regulatory_import",
        ]
    )
    disabled_providers: list[str] = Field(
        default_factory=lambda: ["bse_corporate", "fbil_reference_rate"]
    )
    watchlist_symbols: list[str] = Field(
        default_factory=lambda: [
            "JPL.NS",
            "BHARTIARTL.NS",
            "IDEA.NS",
            "RELIANCE.NS",
            "HDFCBANK.NS",
            "ICICIBANK.NS",
            "AXISBANK.NS",
            "SBIN.NS",
            "^NSEI",
            "^NSEBANK",
            "^BSESN",
            "^INDIAVIX",
            "^GSPC",
            "USDINR=X",
            "GC=F",
            "BZ=F",
        ]
    )
    tracked_companies: list[str] = Field(
        default_factory=lambda: ["airtel", "reliance", "jio", "rjil", "vi", "hdfc", "icici", "axis"]
    )
    tracked_series_categories: list[str] = Field(
        default_factory=lambda: [
            "fx_reference_rates",
            "monetary_policy",
            "banking_liquidity",
            "gsec_yields",
            "banking_system",
            "sectoral_credit",
            "monetary_aggregates",
            "fx_reserves",
            "telecom_monthly",
            "telecom_quarterly",
        ]
    )
    max_concurrent_jobs: int = Field(default=2, ge=1, le=16)
    per_provider_concurrency: int = Field(default=1, ge=1, le=4)
    max_attempts: int = Field(default=3, ge=1, le=10)
    cooldown_seconds: int = Field(default=300, ge=30, le=3600)
    backfill_queue_priority: int = Field(default=80, ge=10, le=100)
    incremental_queue_priority: int = Field(default=20, ge=1, le=50)
    doc_processing_batch_limit: int = Field(default=10, ge=1, le=100)
    rag_refresh_mode: Literal["bm25_only", "hybrid_incremental", "manual"] = "bm25_only"
    auto_validation: bool = True
    auto_promote_eligible_non_fundamental: bool = True
    auto_promote_fundamentals: bool = False
    duckdb_threads: int = Field(default=2, ge=1, le=16)
    duckdb_memory_limit: str = "512MB"
    intervals: IntervalConfig = Field(default_factory=IntervalConfig)
    backfill_windows: BackfillWindowConfig = Field(default_factory=BackfillWindowConfig)
    retention: RetentionPolicyConfig = Field(default_factory=RetentionPolicyConfig)


def profile_defaults(profile: OpsProfileName) -> dict[str, Any]:
    """Return profile-specific overrides tuned for local workstations vs targeted sync."""
    if profile == "full":
        return {
            "profile": "full",
            "enabled_categories": list(ALL_CATEGORIES),
            "max_concurrent_jobs": 4,
            "per_provider_concurrency": 2,
            "doc_processing_batch_limit": 25,
            "rag_refresh_mode": "hybrid_incremental",
            "duckdb_threads": 4,
            "duckdb_memory_limit": "1536MB",
        }
    if profile == "lightweight":
        return {
            "profile": "lightweight",
            "enabled_categories": ["market", "corporate", "regulatory", "fundamentals", "documents", "analytics"],
            "max_concurrent_jobs": 2,
            "per_provider_concurrency": 1,
            "doc_processing_batch_limit": 8,
            "rag_refresh_mode": "bm25_only",
            "duckdb_threads": 2,
            "duckdb_memory_limit": "512MB",
        }
    if profile == "market_only":
        return {
            "profile": "market_only",
            "enabled_categories": ["market", "analytics"],
            "enabled_providers": ["yahoo_finance_market"],
            "max_concurrent_jobs": 2,
            "per_provider_concurrency": 1,
        }
    if profile == "corporate_only":
        return {
            "profile": "corporate_only",
            "enabled_categories": ["corporate", "fundamentals", "documents", "analytics"],
            "enabled_providers": ["nse_corporate", "official_ir", "sec_edgar", "yahoo_actions"],
            "max_concurrent_jobs": 2,
            "per_provider_concurrency": 1,
        }
    if profile == "regulatory_only":
        return {
            "profile": "regulatory_only",
            "enabled_categories": ["regulatory", "documents", "analytics"],
            "enabled_providers": [
                "rbi_fx",
                "rbi_policy",
                "rbi_liquidity",
                "rbi_yields",
                "rbi_banking",
                "rbi_sectoral",
                "rbi_macro",
                "trai_monthly",
                "trai_qpir",
                "manual_regulatory_import",
            ],
            "max_concurrent_jobs": 2,
            "per_provider_concurrency": 1,
        }
    # offline
    return {
        "profile": "offline",
        "enabled_categories": ["documents", "analytics"],
        "enabled_providers": ["manual_regulatory_import"],
        "max_concurrent_jobs": 1,
        "per_provider_concurrency": 1,
        "rag_refresh_mode": "bm25_only",
    }


def load_ops_config(
    config_path: Path | None = None,
    *,
    profile_override: OpsProfileName | None = None,
) -> QuantourOpsConfig:
    """Load ops config from YAML/env overrides merged over profile defaults."""
    resolved = (config_path or default_ops_config_path()).expanduser().resolve()
    raw_yaml: dict[str, Any] = {}
    if resolved.is_file():
        loaded = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw_yaml = dict(loaded)

    env_profile = os.environ.get("QUANTOUR_OPS_PROFILE", "").strip().lower()
    selected_profile: OpsProfileName = (
        profile_override
        or (env_profile if env_profile in {"full", "lightweight", "market_only", "corporate_only", "regulatory_only", "offline"} else None)  # type: ignore[assignment]
        or raw_yaml.get("profile")
        or "lightweight"
    )
    merged: dict[str, Any] = profile_defaults(selected_profile)
    # Apply explicit YAML fields when YAML targets same profile or provides non-default customization
    for k, v in raw_yaml.items():
        if k == "profile" and profile_override is not None:
            continue
        if profile_override is not None and k in merged:
            # Explicit CLI/test profile override preserves targeted category/resource bounds
            continue
        merged[k] = v
    merged["profile"] = selected_profile
    return QuantourOpsConfig.model_validate(merged)


def write_default_ops_config(
    config_path: Path | None = None,
    *,
    profile: OpsProfileName = "lightweight",
    overwrite: bool = False,
) -> Path:
    """Persist an external user-editable YAML config file with documented defaults."""
    resolved = (config_path or default_writable_ops_config_path()).expanduser().resolve()
    if resolved.exists() and not overwrite:
        return resolved
    resolved.parent.mkdir(parents=True, exist_ok=True)
    cfg = QuantourOpsConfig.model_validate(profile_defaults(profile))
    resolved.write_text(
        "# Quantour Local Acquisition & Scheduling Configuration\n"
        + "# Profiles: full | lightweight | market_only | corporate_only | regulatory_only | offline\n"
        + yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False),
        encoding="utf-8",
    )
    return resolved
