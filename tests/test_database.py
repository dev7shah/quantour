"""Unit tests for DuckDB schema, foreign-key safe upserts, and audit views."""

from __future__ import annotations

from pathlib import Path

from quantour.core.database import QuantourDatabase


def test_database_schema_upsert_idempotency_and_views(
    tmp_path: Path,
    sample_industry,
    sample_company,
    sample_period,
    sample_metrics,
    sample_source,
    obs_factory,
) -> None:
    db_path = tmp_path / "test_quantour.duckdb"
    obs_valid = obs_factory()
    obs_null = obs_factory(
        observation_id="airtel_2025-Q2_capex_null",
        metric_id="ebitda_margin",
        raw_value=None,
        raw_unit=None,
        canonical_value=None,
        canonical_unit="PERCENT",
        source_page_number=None,
        evidence_snippet=None,
        review_status="missing",
        review_reason="Not disclosed",
    )

    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([sample_industry])
        db.upsert_companies([sample_company])
        db.upsert_periods([sample_period])
        db.upsert_metrics(sample_metrics)
        db.upsert_sources([sample_source])
        db.upsert_observations([obs_valid, obs_null])

        # Re-upserting parent rows must succeed without violating child foreign keys.
        db.upsert_companies([sample_company])
        db.upsert_sources([sample_source])

        audit_df = db.query_df("SELECT * FROM v_observation_audit ORDER BY observation_id")
        assert len(audit_df) == 2
        null_row = audit_df[audit_df["observation_id"] == "airtel_2025-Q2_capex_null"].iloc[0]
        assert null_row["canonical_value"] != null_row["canonical_value"]  # NaN / SQL NULL

        coverage_df = db.query_df("SELECT * FROM v_source_coverage")
        assert len(coverage_df) == 1
        assert coverage_df.iloc[0]["source_id"] == "test_src_2025_q2"
