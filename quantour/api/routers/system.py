"""System readiness and dataset metadata endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Literal

from fastapi import APIRouter, Depends

from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import compute_dataset_version, get_ro_db
from quantour.api.schemas import (
    DatasetCountsModel,
    DatasetMetadataResponse,
    HealthResponse,
    PeriodSpanModel,
    ReadinessResponse,
)
from quantour.api.utils import clean_int, clean_iso_datetime, clean_str
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql
from quantour.industries.registry import list_supported_industries
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER

router = APIRouter(tags=["System & Metadata"])


def _safe_db_label(settings: ApiSettings) -> str:
    if settings.deployment_mode == "public" or settings.environment == "production":
        return settings.db_path.name
    return settings.db_path.as_posix()


def _policy_selector(settings: ApiSettings, is_synthetic: bool) -> str | None:
    if settings.deployment_mode != "public":
        return None
    if is_synthetic:
        return "synthetic_demo_fallback"
    return "project_owner" if settings.deployment_policy == "owner_full_data" else "strict_licensing_config"


def _detect_data_origin(
    db: QuantourDatabase,
    settings: ApiSettings,
) -> tuple[Literal["local_research", "owner_full_data", "verified_public", "synthetic_demo", "empty"], bool, str | None]:
    def _inspect() -> tuple[Literal["local_research", "owner_full_data", "verified_public", "synthetic_demo", "empty"], bool, str | None]:
        df = execute_readonly_sql(
            """
            SELECT
                COUNT(*) AS total_sources,
                COUNT(*) FILTER (WHERE source_type = 'synthetic_demo') AS synthetic_sources,
                COUNT(*) FILTER (WHERE source_type = 'edgar_filing') AS edgar_sources
            FROM sources
            """,
            db=db,
        )
        total_src = int(df["total_sources"].iloc[0]) if not df.empty else 0
        syn_src = int(df["synthetic_sources"].iloc[0]) if not df.empty else 0
        edgar_src = int(df["edgar_sources"].iloc[0]) if not df.empty else 0

        if syn_src > 0 and syn_src == total_src:
            return (
                "synthetic_demo",
                True,
                "SYNTHETIC DEMONSTRATION DATA — Placeholder figures for architecture preview only; not reported financials.",
            )
        if settings.deployment_mode == "public":
            if total_src == 0:
                return ("empty", False, "Public snapshot contains zero records.")
            if settings.deployment_policy == "owner_full_data":
                return (
                    "owner_full_data",
                    False,
                    "Serving complete real-data warehouse under project-owner full-data policy; original source attribution and unresolved third-party redistribution metadata are preserved.",
                )
            if edgar_src == total_src:
                return ("verified_public", False, "Serving public-domain SEC EDGAR demonstration snapshot.")
            return ("empty", False, "Strict licensing mode excluded unresolved non-EDGAR records.")
        return ("local_research", False, None)

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="data_origin",
        key=(settings.deployment_mode, settings.deployment_policy, settings.environment),
        builder=_inspect,
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Readiness and read-only DuckDB health check",
)
def get_health(
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> HealthResponse:
    """Verify read-only DuckDB availability and return dataset fingerprint."""

    def _build() -> HealthResponse:
        execute_readonly_sql("SELECT 1 AS ok", db=db)
        dataset_version = compute_dataset_version(db, settings.db_path)
        data_origin, is_synthetic, _ = _detect_data_origin(db, settings)
        return HealthResponse(
            status="ok",
            api_title=settings.api_title,
            api_version=settings.api_version,
            database_ready=True,
            read_only=db.read_only,
            db_path=_safe_db_label(settings),
            dataset_version=dataset_version,
            supported_industries=list_supported_industries(),
            environment=settings.environment,
            deployment_mode=settings.deployment_mode,
            deployment_policy=settings.deployment_policy,
            policy_selected_by=_policy_selector(settings, is_synthetic),
            data_origin=data_origin,
            is_synthetic_demo=is_synthetic,
            rag_retrieval_mode=settings.rag_retrieval_mode,
        )

    if settings.deployment_mode == "public":
        probe_revision = settings.db_path.stat().st_ctime_ns
        return get_ro_cache().get_or_compute_for_db(
            db,
            namespace="system.health",
            key=(
                settings.deployment_mode,
                settings.deployment_policy,
                settings.environment,
                probe_revision,
            ),
            builder=_build,
        )
    return _build()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Lightweight platform readiness probe",
)
def get_readiness(
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ReadinessResponse:
    """Verify DuckDB readability periodically locally and once per public bundle revision."""

    def _check() -> ReadinessResponse:
        execute_readonly_sql("SELECT 1 AS ok", db=db)
        return ReadinessResponse(
            status="ready",
            database_ready=True,
            read_only=db.read_only,
            deployment_mode=settings.deployment_mode,
            environment=settings.environment,
            dataset_version=compute_dataset_version(db, settings.db_path),
        )

    # The public bundle integrity check runs on every request. An unchanged,
    # already-verified database does not need another slot in the analytics queue.
    probe_revision = (
        settings.db_path.stat().st_ctime_ns
        if settings.deployment_mode == "public"
        else int(time.monotonic() // 15)
    )
    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="system.ready",
        key=(settings.deployment_mode, settings.environment, probe_revision),
        builder=_check,
    )


@router.get(
    "/meta/dataset",
    response_model=DatasetMetadataResponse,
    summary="Dataset fingerprint, table counts, and audit timestamps",
)
def get_dataset_metadata(
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> DatasetMetadataResponse:
    """Return read-only DuckDB inventory counts, span, and deterministic version fingerprint."""

    def _build() -> DatasetMetadataResponse:
        stat = settings.db_path.stat()
        modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        dataset_version = compute_dataset_version(db, settings.db_path)
        supported = list_supported_industries()
        data_origin, is_synthetic, public_warning = _detect_data_origin(db, settings)

        placeholders = ", ".join("?" for _ in supported)
        ind_expr = (
            f"(SELECT COUNT(*) FROM industries WHERE industry_id IN ({placeholders}))"
            if supported
            else "0"
        )
        counts_df = execute_readonly_sql(
            f"""
            SELECT
                {ind_expr} AS industry_cnt,
                (SELECT COUNT(*) FROM companies) AS company_cnt,
                (SELECT COUNT(*) FROM reporting_periods) AS period_cnt,
                (SELECT COUNT(*) FROM metrics) AS metric_cnt,
                (SELECT COUNT(*) FROM sources) AS source_cnt,
                (SELECT COUNT(*) FROM observations) AS obs_total,
                (SELECT COUNT(*) FROM observations WHERE validation_status = 'valid' AND canonical_value IS NOT NULL) AS obs_valid,
                (SELECT COUNT(*) FROM observations WHERE validation_status = 'quarantined') AS obs_quarantined,
                (SELECT COUNT(*) FROM observations WHERE validation_status = 'missing') AS obs_missing,
                (SELECT MAX(ingested_at) FROM observations) AS latest_ingested_at,
                (SELECT COUNT(*) FROM validation_issues) AS issue_cnt,
                (SELECT MAX(run_timestamp) FROM validation_issues) AS latest_validation_run
            """,
            supported if supported else None,
            db=db,
        )
        span_df = execute_readonly_sql(
            """
            SELECT
                ARG_MIN(period_id, period_start_date) AS min_period_id,
                ARG_MAX(period_id, period_start_date) AS max_period_id,
                COUNT(*) AS period_count
            FROM reporting_periods
            """,
            db=db,
        )
        row = counts_df.iloc[0]

        return DatasetMetadataResponse(
            dataset_version=dataset_version,
            db_path=_safe_db_label(settings),
            db_size_bytes=int(stat.st_size),
            db_modified_at=modified_at,
            read_only=db.read_only,
            supported_industries=supported,
            counts=DatasetCountsModel(
                industries=clean_int(row.get("industry_cnt")) or 0,
                companies=clean_int(row.get("company_cnt")) or 0,
                periods=clean_int(row.get("period_cnt")) or 0,
                metrics=clean_int(row.get("metric_cnt")) or 0,
                sources=clean_int(row.get("source_cnt")) or 0,
                observations_total=clean_int(row.get("obs_total")) or 0,
                observations_valid=clean_int(row.get("obs_valid")) or 0,
                observations_quarantined=clean_int(row.get("obs_quarantined")) or 0,
                observations_missing=clean_int(row.get("obs_missing")) or 0,
                validation_issues=clean_int(row.get("issue_cnt")) or 0,
            ),
            latest_ingested_at=clean_iso_datetime(row.get("latest_ingested_at")),
            latest_validation_run=clean_iso_datetime(row.get("latest_validation_run")),
            period_span=PeriodSpanModel(
                min_period_id=clean_str(span_df["min_period_id"].iloc[0]),
                max_period_id=clean_str(span_df["max_period_id"].iloc[0]),
                period_count=clean_int(span_df["period_count"].iloc[0]) or 0,
            ),
            non_causal_disclaimer=NON_CAUSAL_DISCLAIMER,
            environment=settings.environment,
            deployment_mode=settings.deployment_mode,
            deployment_policy=settings.deployment_policy,
            policy_selected_by=_policy_selector(settings, is_synthetic),
            data_origin=data_origin,
            is_synthetic_demo=is_synthetic,
            public_warning=public_warning,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="dataset_metadata",
        key=(settings.deployment_mode, settings.deployment_policy, settings.environment),
        builder=_build,
    )
