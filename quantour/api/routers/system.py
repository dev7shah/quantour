"""System readiness and dataset metadata endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import compute_dataset_version, get_ro_db
from quantour.api.schemas import (
    DatasetCountsModel,
    DatasetMetadataResponse,
    HealthResponse,
    PeriodSpanModel,
)
from quantour.api.utils import clean_int, clean_iso_datetime, clean_str
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql
from quantour.industries.registry import list_supported_industries
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER

router = APIRouter(tags=["System & Metadata"])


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
    execute_readonly_sql("SELECT 1 AS ok", db=db)
    dataset_version = compute_dataset_version(db, settings.db_path)
    return HealthResponse(
        status="ok",
        api_title=settings.api_title,
        api_version=settings.api_version,
        database_ready=True,
        read_only=db.read_only,
        db_path=settings.db_path.as_posix(),
        dataset_version=dataset_version,
        supported_industries=list_supported_industries(),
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
    stat = settings.db_path.stat()
    modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    dataset_version = compute_dataset_version(db, settings.db_path)
    supported = list_supported_industries()

    placeholders = ", ".join("?" for _ in supported)
    ind_cnt = (
        int(
            execute_readonly_sql(
                f"SELECT COUNT(*) AS cnt FROM industries WHERE industry_id IN ({placeholders})",
                supported,
                db=db,
            )["cnt"].iloc[0]
        )
        if supported
        else 0
    )
    comp_cnt = int(execute_readonly_sql("SELECT COUNT(*) AS cnt FROM companies", db=db)["cnt"].iloc[0])
    period_cnt = int(
        execute_readonly_sql("SELECT COUNT(*) AS cnt FROM reporting_periods", db=db)["cnt"].iloc[0]
    )
    metric_cnt = int(execute_readonly_sql("SELECT COUNT(*) AS cnt FROM metrics", db=db)["cnt"].iloc[0])
    source_cnt = int(execute_readonly_sql("SELECT COUNT(*) AS cnt FROM sources", db=db)["cnt"].iloc[0])

    obs_df = execute_readonly_sql(
        """
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE validation_status = 'valid' AND canonical_value IS NOT NULL) AS valid_cnt,
            COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quarantined_cnt,
            COUNT(*) FILTER (WHERE validation_status = 'missing') AS missing_cnt,
            MAX(ingested_at) AS latest_ingested_at
        FROM observations
        """,
        db=db,
    )
    val_df = execute_readonly_sql(
        """
        SELECT
            COUNT(*) AS issue_cnt,
            MAX(run_timestamp) AS latest_validation_run
        FROM validation_issues
        """,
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

    return DatasetMetadataResponse(
        dataset_version=dataset_version,
        db_path=settings.db_path.as_posix(),
        db_size_bytes=int(stat.st_size),
        db_modified_at=modified_at,
        read_only=db.read_only,
        supported_industries=supported,
        counts=DatasetCountsModel(
            industries=ind_cnt,
            companies=comp_cnt,
            periods=period_cnt,
            metrics=metric_cnt,
            sources=source_cnt,
            observations_total=clean_int(obs_df["total"].iloc[0]) or 0,
            observations_valid=clean_int(obs_df["valid_cnt"].iloc[0]) or 0,
            observations_quarantined=clean_int(obs_df["quarantined_cnt"].iloc[0]) or 0,
            observations_missing=clean_int(obs_df["missing_cnt"].iloc[0]) or 0,
            validation_issues=clean_int(val_df["issue_cnt"].iloc[0]) or 0,
        ),
        latest_ingested_at=clean_iso_datetime(obs_df["latest_ingested_at"].iloc[0]),
        latest_validation_run=clean_iso_datetime(val_df["latest_validation_run"].iloc[0]),
        period_span=PeriodSpanModel(
            min_period_id=clean_str(span_df["min_period_id"].iloc[0]),
            max_period_id=clean_str(span_df["max_period_id"].iloc[0]),
            period_count=clean_int(span_df["period_count"].iloc[0]) or 0,
        ),
        non_causal_disclaimer=NON_CAUSAL_DISCLAIMER,
    )
