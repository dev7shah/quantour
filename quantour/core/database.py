"""Relational DuckDB storage layer for Quantour.

Why DuckDB:
DuckDB is an embedded, columnar analytical database. Unlike a plain CSV or
SQLite store, it runs fast analytical SQL queries (window functions, pivots,
cross-period aggregations) locally in a single portable `.duckdb` file while
still supporting primary/foreign keys and transactional upserts.

Design note on Foreign Keys and Idempotency:
We use `INSERT INTO ... ON CONFLICT (<pk>) DO UPDATE SET ...` rather than
`INSERT OR REPLACE` because `INSERT OR REPLACE` deletes and re-inserts rows,
which fails when child tables (`observations`, `sources`) hold foreign-key
references to parent dimension tables (`companies`, `metrics`, `periods`).
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Sequence

import duckdb
import pandas as pd

from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
    ValidationIssue,
)

TABLES_DDL = """
CREATE TABLE IF NOT EXISTS industries (
    industry_id VARCHAR PRIMARY KEY,
    industry_name VARCHAR NOT NULL,
    description VARCHAR,
    default_currency VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
    company_id VARCHAR PRIMARY KEY,
    industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
    company_name VARCHAR NOT NULL,
    legal_entity_name VARCHAR NOT NULL,
    ticker VARCHAR,
    exchange VARCHAR,
    parent_company VARCHAR,
    reporting_fiscal_start_month INTEGER NOT NULL,
    default_reporting_scope VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS reporting_periods (
    period_id VARCHAR PRIMARY KEY,
    fiscal_period_code VARCHAR NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period_label VARCHAR NOT NULL,
    period_start_date DATE NOT NULL,
    period_end_date DATE NOT NULL,
    duration_days INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_fiscal_periods (
    company_id VARCHAR NOT NULL REFERENCES companies(company_id),
    period_id VARCHAR NOT NULL REFERENCES reporting_periods(period_id),
    fiscal_period_code VARCHAR NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period_label VARCHAR NOT NULL,
    fiscal_start_date DATE NOT NULL,
    fiscal_end_date DATE NOT NULL,
    duration_days INTEGER NOT NULL,
    PRIMARY KEY (company_id, period_id)
);

CREATE TABLE IF NOT EXISTS metrics (
    metric_id VARCHAR NOT NULL,
    industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
    metric_name VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    canonical_unit VARCHAR NOT NULL,
    aggregation_method VARCHAR NOT NULL,
    comparability_notes VARCHAR NOT NULL,
    expected_min DOUBLE,
    expected_max DOUBLE,
    PRIMARY KEY (industry_id, metric_id)
);

CREATE TABLE IF NOT EXISTS sources (
    source_id VARCHAR PRIMARY KEY,
    industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
    company_id VARCHAR REFERENCES companies(company_id),
    period_id VARCHAR NOT NULL REFERENCES reporting_periods(period_id),
    source_type VARCHAR NOT NULL,
    publisher VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    document_url VARCHAR,
    landing_page_url VARCHAR NOT NULL,
    publication_date DATE,
    expected_status VARCHAR NOT NULL,
    download_status VARCHAR NOT NULL,
    http_status INTEGER,
    local_path VARCHAR,
    sha256_checksum VARCHAR,
    file_size_bytes BIGINT,
    page_count INTEGER,
    downloaded_at TIMESTAMP,
    notes VARCHAR
);

CREATE TABLE IF NOT EXISTS observations (
    observation_id VARCHAR PRIMARY KEY,
    industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
    company_id VARCHAR NOT NULL REFERENCES companies(company_id),
    period_id VARCHAR NOT NULL REFERENCES reporting_periods(period_id),
    metric_id VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL REFERENCES sources(source_id),
    raw_value VARCHAR,
    raw_unit VARCHAR,
    canonical_value DOUBLE,
    canonical_unit VARCHAR NOT NULL,
    reporting_scope VARCHAR NOT NULL,
    scope_group VARCHAR NOT NULL,
    accounting_standard VARCHAR NOT NULL,
    extraction_method VARCHAR NOT NULL,
    source_page_number INTEGER,
    evidence_snippet VARCHAR,
    confidence_score DOUBLE,
    review_status VARCHAR NOT NULL,
    review_reason VARCHAR,
    ingested_at TIMESTAMP NOT NULL,
    null_reason_type VARCHAR,
    transformation_factor DOUBLE,
    transformation_note VARCHAR,
    validation_status VARCHAR NOT NULL DEFAULT 'pending',
    FOREIGN KEY (industry_id, metric_id) REFERENCES metrics(industry_id, metric_id)
);

CREATE TABLE IF NOT EXISTS validation_issues (
    issue_seq INTEGER PRIMARY KEY,
    industry_id VARCHAR NOT NULL DEFAULT 'telecom',
    run_timestamp TIMESTAMP NOT NULL,
    rule_id VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    entity_ref VARCHAR NOT NULL,
    message VARCHAR NOT NULL,
    details_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS ingestion_observation_context (
    observation_id VARCHAR PRIMARY KEY,
    accession VARCHAR,
    taxonomy VARCHAR,
    concept VARCHAR,
    source_period_start DATE,
    source_period_end DATE NOT NULL,
    source_currency VARCHAR,
    source_url VARCHAR,
    source_sha256 VARCHAR
);
"""

PHASE12_VIEW_DDLS: tuple[tuple[str, str], ...] = (
    (
        "v_observation_audit",
        """
CREATE OR REPLACE VIEW v_observation_audit AS
SELECT
    o.observation_id,
    o.industry_id,
    c.company_name,
    o.company_id,
    o.period_id,
    COALESCE(efp.fiscal_period_code, p.fiscal_period_code) AS fiscal_period_code,
    COALESCE(ioc.source_period_end, efp.fiscal_end_date, p.period_end_date) AS period_end_date,
    m.metric_name,
    o.metric_id,
    o.canonical_value,
    o.canonical_unit,
    o.raw_value,
    o.raw_unit,
    o.transformation_factor,
    o.transformation_note,
    o.null_reason_type,
    o.reporting_scope,
    o.scope_group,
    o.accounting_standard,
    o.extraction_method,
    o.confidence_score,
    o.review_status,
    o.validation_status,
    o.review_reason,
    s.source_id,
    s.source_type,
    s.title AS source_title,
    s.document_url,
    o.source_page_number,
    o.evidence_snippet,
    o.ingested_at
FROM observations o
JOIN companies c ON o.company_id = c.company_id
JOIN reporting_periods p ON o.period_id = p.period_id
LEFT JOIN entity_fiscal_periods efp ON o.company_id = efp.company_id AND o.period_id = efp.period_id
LEFT JOIN ingestion_observation_context ioc ON o.observation_id = ioc.observation_id
JOIN metrics m ON o.industry_id = m.industry_id AND o.metric_id = m.metric_id
JOIN sources s ON o.source_id = s.source_id
""".strip(),
    ),
    (
        "v_valid_observations",
        """
CREATE OR REPLACE VIEW v_valid_observations AS
SELECT * FROM v_observation_audit
WHERE validation_status = 'valid' AND canonical_value IS NOT NULL
""".strip(),
    ),
    (
        "v_quarantined_observations",
        """
CREATE OR REPLACE VIEW v_quarantined_observations AS
SELECT * FROM v_observation_audit
WHERE validation_status = 'quarantined'
""".strip(),
    ),
    (
        "v_missing_observations",
        """
CREATE OR REPLACE VIEW v_missing_observations AS
SELECT * FROM v_observation_audit
WHERE validation_status = 'missing'
""".strip(),
    ),
    (
        "v_source_coverage",
        """
CREATE OR REPLACE VIEW v_source_coverage AS
SELECT
    s.industry_id,
    COALESCE(c.company_name, 'Regulator / Industry-Wide') AS entity_name,
    s.company_id,
    p.period_id,
    p.fiscal_period_code,
    s.source_id,
    s.source_type,
    s.publication_date,
    s.expected_status,
    s.download_status,
    s.http_status,
    s.page_count,
    s.sha256_checksum,
    s.document_url,
    s.local_path,
    s.notes
FROM sources s
JOIN reporting_periods p ON s.period_id = p.period_id
LEFT JOIN companies c ON s.company_id = c.company_id
""".strip(),
    ),
)

PHASE3_VIEW_DDLS: tuple[tuple[str, str], ...] = (
    (
        "v_analytics_observations",
        """
CREATE OR REPLACE VIEW v_analytics_observations AS
WITH period_calendar AS (
    SELECT
        period_id,
        fiscal_period_code,
        period_start_date,
        period_end_date,
        fiscal_year,
        duration_days,
        DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
    FROM reporting_periods
)
SELECT
    o.observation_id,
    o.industry_id,
    c.company_name,
    o.company_id,
    o.period_id,
    COALESCE(efp.fiscal_period_code, pc.fiscal_period_code) AS fiscal_period_code,
    COALESCE(ioc.source_period_end, efp.fiscal_end_date, pc.period_end_date) AS period_end_date,
    m.metric_name,
    o.metric_id,
    o.canonical_value,
    o.canonical_unit,
    o.raw_value,
    o.raw_unit,
    o.transformation_factor,
    o.transformation_note,
    o.null_reason_type,
    o.reporting_scope,
    o.scope_group,
    o.accounting_standard,
    o.extraction_method,
    o.confidence_score,
    o.review_status,
    o.validation_status,
    o.review_reason,
    s.source_id,
    s.source_type,
    s.title AS source_title,
    s.document_url,
    o.source_page_number,
    o.evidence_snippet,
    o.ingested_at,
    i.default_currency,
    m.aggregation_method,
    m.category AS metric_category,
    COALESCE(efp.fiscal_start_date, pc.period_start_date) AS period_start_date,
    COALESCE(efp.fiscal_year, pc.fiscal_year) AS fiscal_year,
    COALESCE(efp.duration_days, pc.duration_days) AS duration_days,
    pc.period_seq,
    c.default_reporting_scope,
    c.parent_company,
    s.publisher,
    s.publication_date,
    s.sha256_checksum,
    s.landing_page_url
FROM observations o
JOIN industries i ON o.industry_id = i.industry_id
JOIN companies c ON o.company_id = c.company_id
JOIN metrics m ON o.industry_id = m.industry_id AND o.metric_id = m.metric_id
JOIN period_calendar pc ON o.period_id = pc.period_id
LEFT JOIN entity_fiscal_periods efp ON o.company_id = efp.company_id AND o.period_id = efp.period_id
LEFT JOIN ingestion_observation_context ioc ON o.observation_id = ioc.observation_id
JOIN sources s ON o.source_id = s.source_id
WHERE o.validation_status = 'valid' AND o.canonical_value IS NOT NULL
""".strip(),
    ),
    (
        "v_kpi_timeseries",
        """
CREATE OR REPLACE VIEW v_kpi_timeseries AS
WITH period_calendar AS (
    SELECT
        period_id,
        period_start_date,
        DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
    FROM reporting_periods
),
series_keys AS (
    SELECT DISTINCT
        industry_id,
        company_id,
        reporting_scope,
        scope_group,
        metric_id
    FROM v_analytics_observations
),
calendar_scaffold AS (
    SELECT
        sk.industry_id,
        sk.company_id,
        sk.reporting_scope,
        sk.scope_group,
        sk.metric_id,
        pc.period_id,
        pc.period_seq,
        ao.canonical_value
    FROM series_keys sk
    CROSS JOIN period_calendar pc
    LEFT JOIN v_analytics_observations ao
      ON sk.industry_id = ao.industry_id
     AND sk.company_id = ao.company_id
     AND sk.reporting_scope = ao.reporting_scope
     AND sk.scope_group = ao.scope_group
     AND sk.metric_id = ao.metric_id
     AND pc.period_id = ao.period_id
),
lagged AS (
    SELECT
        industry_id,
        company_id,
        reporting_scope,
        scope_group,
        metric_id,
        period_id,
        period_seq,
        canonical_value,
        LAG(period_id, 1) OVER w AS _cal_prev_1q_period_id,
        LAG(period_seq, 1) OVER w AS _cal_prev_1q_seq,
        LAG(canonical_value, 1) OVER w AS prev_1q_value,
        LAG(period_id, 4) OVER w AS _cal_prev_4q_period_id,
        LAG(period_seq, 4) OVER w AS _cal_prev_4q_seq,
        LAG(canonical_value, 4) OVER w AS prev_4q_value,
        COUNT(canonical_value) OVER (
            PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
            ORDER BY period_seq
            ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
        ) AS _rolling_4q_count,
        AVG(canonical_value) OVER (
            PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
            ORDER BY period_seq
            ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
        ) AS _rolling_4q_avg_raw
    FROM calendar_scaffold
    WINDOW w AS (
        PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
        ORDER BY period_seq
    )
),
base_anchor AS (
    SELECT
        ao.*,
        l._cal_prev_1q_period_id,
        l._cal_prev_1q_seq,
        l.prev_1q_value,
        l._cal_prev_4q_period_id,
        l._cal_prev_4q_seq,
        l.prev_4q_value,
        l._rolling_4q_count,
        l._rolling_4q_avg_raw,
        FIRST_VALUE(ao.period_id) OVER (
            PARTITION BY ao.industry_id, ao.company_id, ao.reporting_scope, ao.scope_group, ao.metric_id
            ORDER BY ao.period_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
        ) AS base_period_id,
        FIRST_VALUE(ao.canonical_value) OVER (
            PARTITION BY ao.industry_id, ao.company_id, ao.reporting_scope, ao.scope_group, ao.metric_id
            ORDER BY ao.period_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
        ) AS base_value
    FROM v_analytics_observations ao
    JOIN lagged l
      ON ao.industry_id = l.industry_id
     AND ao.company_id = l.company_id
     AND ao.reporting_scope = l.reporting_scope
     AND ao.scope_group = l.scope_group
     AND ao.metric_id = l.metric_id
     AND ao.period_id = l.period_id
)
SELECT
    observation_id,
    industry_id,
    company_id,
    company_name,
    period_id,
    fiscal_period_code,
    fiscal_year,
    period_start_date,
    period_end_date,
    period_seq,
    metric_id,
    metric_name,
    metric_category,
    reporting_scope,
    scope_group,
    canonical_value,
    canonical_unit,
    default_currency,
    aggregation_method,
    accounting_standard,
    source_id,
    source_title,
    publisher,
    publication_date,
    source_page_number,
    document_url,
    landing_page_url,
    sha256_checksum,
    CASE WHEN prev_1q_value IS NOT NULL THEN _cal_prev_1q_period_id ELSE NULL END AS prev_1q_period_id,
    CASE WHEN prev_1q_value IS NOT NULL THEN _cal_prev_1q_seq ELSE NULL END AS prev_1q_seq,
    prev_1q_value,
    COALESCE(prev_1q_value IS NOT NULL AND (period_seq - _cal_prev_1q_seq = 1), FALSE) AS qoq_is_adjacent,
    CASE
        WHEN prev_1q_value IS NOT NULL AND (period_seq - _cal_prev_1q_seq = 1)
        THEN canonical_value - prev_1q_value
        ELSE NULL
    END AS qoq_diff,
    CASE
        WHEN prev_1q_value IS NOT NULL AND (period_seq - _cal_prev_1q_seq = 1) AND prev_1q_value > 0
        THEN ((canonical_value - prev_1q_value) / prev_1q_value) * 100.0
        ELSE NULL
    END AS qoq_pct,
    CASE WHEN prev_4q_value IS NOT NULL THEN _cal_prev_4q_period_id ELSE NULL END AS prev_4q_period_id,
    CASE WHEN prev_4q_value IS NOT NULL THEN _cal_prev_4q_seq ELSE NULL END AS prev_4q_seq,
    prev_4q_value,
    COALESCE(prev_4q_value IS NOT NULL AND (period_seq - _cal_prev_4q_seq = 4), FALSE) AS yoy_is_adjacent,
    CASE
        WHEN prev_4q_value IS NOT NULL AND (period_seq - _cal_prev_4q_seq = 4)
        THEN canonical_value - prev_4q_value
        ELSE NULL
    END AS yoy_diff,
    CASE
        WHEN prev_4q_value IS NOT NULL AND (period_seq - _cal_prev_4q_seq = 4) AND prev_4q_value > 0
        THEN ((canonical_value - prev_4q_value) / prev_4q_value) * 100.0
        ELSE NULL
    END AS yoy_pct,
    CASE
        WHEN _rolling_4q_count = 4 THEN _rolling_4q_avg_raw
        ELSE NULL
    END AS rolling_4q_avg,
    base_period_id,
    base_value,
    CASE
        WHEN base_value > 0 THEN (canonical_value / base_value) * 100.0
        ELSE NULL
    END AS indexed_value
FROM base_anchor
""".strip(),
    ),
    (
        "v_peer_benchmarks",
        """
CREATE OR REPLACE VIEW v_peer_benchmarks AS
SELECT
    observation_id,
    industry_id,
    company_id,
    company_name,
    period_id,
    fiscal_period_code,
    fiscal_year,
    period_start_date,
    period_end_date,
    period_seq,
    metric_id,
    metric_name,
    metric_category,
    reporting_scope,
    scope_group,
    canonical_value,
    canonical_unit,
    default_currency,
    aggregation_method,
    accounting_standard,
    source_id,
    source_title,
    publisher,
    publication_date,
    source_page_number,
    document_url,
    landing_page_url,
    sha256_checksum,
    COUNT(*) OVER w_peer AS peer_count,
    RANK() OVER (
        PARTITION BY industry_id, period_id, scope_group, metric_id, canonical_unit
        ORDER BY canonical_value DESC
    ) AS peer_rank,
    DENSE_RANK() OVER (
        PARTITION BY industry_id, period_id, scope_group, metric_id, canonical_unit
        ORDER BY canonical_value DESC
    ) AS peer_dense_rank,
    AVG(canonical_value) OVER w_peer AS peer_mean,
    MIN(canonical_value) OVER w_peer AS peer_min,
    MAX(canonical_value) OVER w_peer AS peer_max,
    canonical_value - AVG(canonical_value) OVER w_peer AS delta_vs_peer_mean,
    CASE
        WHEN AVG(canonical_value) OVER w_peer > 0
        THEN ((canonical_value - AVG(canonical_value) OVER w_peer) / AVG(canonical_value) OVER w_peer) * 100.0
        ELSE NULL
    END AS pct_vs_peer_mean
FROM v_analytics_observations
WINDOW w_peer AS (
    PARTITION BY industry_id, period_id, scope_group, metric_id, canonical_unit
)
""".strip(),
    ),
    (
        "v_comparable_peer_groups",
        """
CREATE OR REPLACE VIEW v_comparable_peer_groups AS
WITH company_series AS (
    SELECT
        industry_id,
        scope_group,
        reporting_scope,
        company_id,
        company_name,
        metric_id,
        metric_name,
        canonical_unit,
        default_currency,
        aggregation_method,
        COUNT(DISTINCT period_id) AS valid_periods_count,
        ARG_MIN(period_id, period_start_date) AS min_period_id,
        ARG_MAX(period_id, period_start_date) AS max_period_id,
        MIN(period_start_date) AS min_period_start_date,
        MAX(period_end_date) AS max_period_end_date
    FROM v_analytics_observations
    GROUP BY
        industry_id,
        scope_group,
        reporting_scope,
        company_id,
        company_name,
        metric_id,
        metric_name,
        canonical_unit,
        default_currency,
        aggregation_method
)
SELECT
    *,
    COUNT(DISTINCT company_id) OVER (
        PARTITION BY industry_id, scope_group, metric_id, canonical_unit, default_currency, aggregation_method
    ) AS peer_group_company_count,
    COUNT(DISTINCT company_id) OVER (
        PARTITION BY industry_id, scope_group, metric_id, canonical_unit, default_currency, aggregation_method
    ) > 1 AS is_peer_comparable
FROM company_series
""".strip(),
    ),
    (
        "v_source_provenance",
        """
CREATE OR REPLACE VIEW v_source_provenance AS
WITH obs_counts AS (
    SELECT
        source_id,
        COUNT(*) AS total_observations,
        COUNT(*) FILTER (WHERE validation_status = 'valid' AND canonical_value IS NOT NULL) AS valid_count,
        COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quarantined_count,
        COUNT(*) FILTER (WHERE validation_status = 'missing') AS missing_count
    FROM observations
    GROUP BY source_id
)
SELECT
    s.source_id,
    s.industry_id,
    i.industry_name,
    s.company_id,
    COALESCE(c.company_name, 'Regulator / Industry-Wide') AS entity_name,
    s.period_id,
    p.fiscal_period_code,
    p.fiscal_year,
    p.period_end_date,
    s.source_type,
    s.publisher,
    s.title,
    s.publication_date,
    s.expected_status,
    s.download_status,
    s.http_status,
    s.local_path,
    s.sha256_checksum,
    s.file_size_bytes,
    s.page_count,
    s.downloaded_at,
    s.document_url,
    s.landing_page_url,
    s.notes,
    COALESCE(oc.total_observations, 0) AS total_observations,
    COALESCE(oc.valid_count, 0) AS valid_count,
    COALESCE(oc.quarantined_count, 0) AS quarantined_count,
    COALESCE(oc.missing_count, 0) AS missing_count
FROM sources s
JOIN industries i ON s.industry_id = i.industry_id
JOIN reporting_periods p ON s.period_id = p.period_id
LEFT JOIN companies c ON s.company_id = c.company_id
LEFT JOIN obs_counts oc ON s.source_id = oc.source_id
""".strip(),
    ),
    (
        "v_data_coverage_gaps",
        """
CREATE OR REPLACE VIEW v_data_coverage_gaps AS
WITH period_calendar AS (
    SELECT
        period_id,
        fiscal_period_code,
        fiscal_year,
        period_start_date,
        period_end_date,
        DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
    FROM reporting_periods
),
active_scopes AS (
    SELECT DISTINCT
        industry_id,
        company_id,
        reporting_scope,
        scope_group
    FROM observations
),
scope_metrics AS (
    SELECT DISTINCT
        industry_id,
        scope_group,
        metric_id
    FROM observations
),
observed_series AS (
    SELECT DISTINCT
        industry_id,
        company_id,
        reporting_scope,
        scope_group,
        metric_id
    FROM observations
),
cell_obs AS (
    SELECT
        industry_id,
        company_id,
        reporting_scope,
        scope_group,
        period_id,
        metric_id,
        COUNT(*) AS total_rows,
        COUNT(*) FILTER (WHERE validation_status = 'valid' AND canonical_value IS NOT NULL) AS valid_count,
        COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quarantined_count,
        COUNT(*) FILTER (WHERE validation_status = 'missing' AND null_reason_type = 'not_applicable') AS missing_na_count,
        COUNT(*) FILTER (WHERE validation_status = 'missing' AND COALESCE(null_reason_type, 'unknown_not_disclosed') <> 'not_applicable') AS missing_unknown_count,
        MAX(null_reason_type) FILTER (WHERE validation_status = 'missing') AS null_reason_type,
        STRING_AGG(DISTINCT review_reason, '; ' ORDER BY review_reason) FILTER (WHERE review_reason IS NOT NULL AND review_reason <> '') AS review_reasons
    FROM observations
    GROUP BY
        industry_id,
        company_id,
        reporting_scope,
        scope_group,
        period_id,
        metric_id
)
SELECT
    a.industry_id,
    a.company_id,
    c.company_name,
    a.reporting_scope,
    a.scope_group,
    pc.period_id,
    pc.fiscal_period_code,
    pc.fiscal_year,
    pc.period_start_date,
    pc.period_end_date,
    pc.period_seq,
    sm.metric_id,
    m.metric_name,
    m.category AS metric_category,
    m.canonical_unit,
    m.aggregation_method,
    (os.metric_id IS NOT NULL) AS is_series_observed,
    COALESCE(co.total_rows, 0) AS observation_count,
    COALESCE(co.valid_count, 0) AS valid_count,
    COALESCE(co.quarantined_count, 0) AS quarantined_count,
    COALESCE(co.missing_na_count, 0) AS missing_na_count,
    COALESCE(co.missing_unknown_count, 0) AS missing_unknown_count,
    co.null_reason_type,
    co.review_reasons,
    CASE
        WHEN COALESCE(co.valid_count, 0) > 0 THEN 'valid'
        WHEN COALESCE(co.quarantined_count, 0) > 0 THEN 'quarantined'
        WHEN COALESCE(co.missing_na_count, 0) > 0 THEN 'missing_not_applicable'
        WHEN COALESCE(co.missing_unknown_count, 0) > 0 THEN 'missing_unknown_not_disclosed'
        ELSE 'unrecorded_gap'
    END AS coverage_status
FROM active_scopes a
JOIN scope_metrics sm
  ON a.industry_id = sm.industry_id
 AND a.scope_group = sm.scope_group
CROSS JOIN period_calendar pc
JOIN companies c
  ON a.company_id = c.company_id
JOIN metrics m
  ON sm.industry_id = m.industry_id
 AND sm.metric_id = m.metric_id
LEFT JOIN observed_series os
  ON a.industry_id = os.industry_id
 AND a.company_id = os.company_id
 AND a.reporting_scope = os.reporting_scope
 AND a.scope_group = os.scope_group
 AND sm.metric_id = os.metric_id
LEFT JOIN cell_obs co
  ON a.industry_id = co.industry_id
 AND a.company_id = co.company_id
 AND a.reporting_scope = co.reporting_scope
 AND a.scope_group = co.scope_group
 AND pc.period_id = co.period_id
 AND sm.metric_id = co.metric_id
""".strip(),
    ),
)

VIEW_DDLS: tuple[tuple[str, str], ...] = PHASE12_VIEW_DDLS + PHASE3_VIEW_DDLS

SCHEMA_DDL = "\n\n".join([TABLES_DDL.strip(), *(sql.strip() + ";" for _, sql in VIEW_DDLS)])

FORBIDDEN_READONLY_SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "UPSERT",
        "DROP",
        "CREATE",
        "ALTER",
        "TRUNCATE",
        "ATTACH",
        "DETACH",
        "COPY",
        "EXPORT",
        "IMPORT",
        "PRAGMA",
        "SET",
        "RESET",
        "CALL",
        "VACUUM",
        "CHECKPOINT",
        "USE",
        "LOAD",
        "INSTALL",
        "EXECUTE",
        "PREPARE",
        "DEALLOCATE",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
    }
)


def validate_readonly_sql(sql: str) -> str:
    """Validate that `sql` is a single read-only SELECT or WITH query.

    Scans outside single-quoted strings (`'...'`), C-style escape strings
    (`E'...'` / `e'...'`), double-quoted identifiers (`"..."`), backtick-quoted
    identifiers (`` `...` ``), dollar-quoted strings (`$$...$$` / `$tag$...$tag$`),
    `--` line comments, and nested `/* ... */` block comments so column names like
    `created_at`, functions like `REPLACE(...)`, and string literals like `'DROP'`
    are permitted while DML/DDL/admin/file statements and multi-statement `;`
    payloads are rejected with `PermissionError`. Also verifies the parsed AST
    with `duckdb.extract_statements` as defense-in-depth against lexer differentials.
    """
    if not isinstance(sql, str):
        raise ValueError("SQL query must be a string.")

    n = len(sql)
    i = 0
    tokens: list[tuple[str, str]] = []  # ("word" | "punct" | "literal" | "ident" | "other", value)

    while i < n:
        ch = sql[i]

        # Skip whitespace
        if ch.isspace():
            i += 1
            continue

        # Line comment: -- ...
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            continue

        # Block comment: /* ... */ (supports nesting in DuckDB/PostgreSQL)
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if sql[i] == "/" and i + 1 < n and sql[i + 1] == "*":
                    depth += 1
                    i += 2
                elif sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth > 0:
                raise ValueError("Unterminated block comment in SQL query.")
            continue

        # C-style escape string literal: E'...' or e'...' (not preceded by identifier char)
        if (
            ch in {"E", "e"}
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))
        ):
            i += 2
            closed = False
            while i < n:
                if sql[i] == "\\":
                    if i + 1 >= n:
                        raise ValueError("Unterminated escape sequence in SQL string literal.")
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError("Unterminated string literal in SQL query.")
            tokens.append(("literal", "E''"))
            continue

        # Single-quoted string literal: '...' (with '' escaping)
        if ch == "'":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError("Unterminated string literal in SQL query.")
            tokens.append(("literal", "''"))
            continue

        # Double-quoted identifier: "..." (with "" escaping)
        if ch == '"':
            i += 1
            closed = False
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError("Unterminated quoted identifier in SQL query.")
            tokens.append(("ident", '""'))
            continue

        # Backtick-quoted identifier: `...` (with `` escaping)
        if ch == "`":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "`":
                    if i + 1 < n and sql[i + 1] == "`":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError("Unterminated backtick-quoted identifier in SQL query.")
            tokens.append(("ident", "``"))
            continue

        # Dollar-quoted string literal: $$...$$ or $tag$...$tag$ (tag: empty or [A-Za-z_][A-Za-z0-9_]*)
        if ch == "$":
            tag_end: int | None = None
            if i + 1 < n and sql[i + 1] == "$":
                tag_end = i + 1
            elif i + 1 < n and sql[i + 1].isascii() and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
                pos = i + 2
                while pos < n and sql[pos].isascii() and (sql[pos].isalnum() or sql[pos] == "_"):
                    pos += 1
                if pos < n and sql[pos] == "$":
                    tag_end = pos
            if tag_end is not None:
                tag = sql[i : tag_end + 1]
                close_pos = sql.find(tag, tag_end + 1)
                if close_pos == -1:
                    raise ValueError("Unterminated dollar-quoted string in SQL query.")
                i = close_pos + len(tag)
                tokens.append(("literal", "$$"))
                continue

        # Semicolon / parentheses punctuation
        if ch in {";", "(", ")"}:
            tokens.append(("punct", ch))
            i += 1
            continue

        # Unquoted keyword / identifier token
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            tokens.append(("word", sql[start:i]))
            continue

        # Numeric or operator character
        tokens.append(("other", ch))
        i += 1

    if not tokens:
        raise ValueError("SQL query must not be empty.")

    # Enforce single-statement rule: no tokens may appear before an initial ';'
    # or after a ';' separator.
    saw_semicolon = False
    for idx, (kind, val) in enumerate(tokens):
        if kind == "punct" and val == ";":
            if idx == 0:
                raise PermissionError("Leading semicolon / empty statement is not permitted in read-only SQL.")
            if saw_semicolon:
                raise PermissionError("Multiple SQL statements are not permitted in read-only mode.")
            saw_semicolon = True
        elif saw_semicolon:
            raise PermissionError("Multiple SQL statements are not permitted in read-only mode.")

    # Find first non-parenthesis token (skipping trailing ';' already handled above)
    first_token: tuple[str, str] | None = None
    for kind, val in tokens:
        if kind == "punct" and val in {"(", ";"}:
            continue
        first_token = (kind, val)
        break

    if first_token is None or first_token[0] != "word":
        raise PermissionError("Read-only SQL must begin with SELECT or WITH.")

    if first_token[1].upper() not in {"SELECT", "WITH"}:
        raise PermissionError(
            f"Read-only SQL must begin with SELECT or WITH, got '{first_token[1]}'."
        )

    for kind, val in tokens:
        if kind == "word" and val.upper() in FORBIDDEN_READONLY_SQL_KEYWORDS:
            raise PermissionError(
                f"Forbidden SQL keyword '{val.upper()}' is not permitted in read-only mode."
            )

    stripped = sql.strip()
    try:
        stmts = duckdb.extract_statements(stripped)
    except duckdb.ParserException as exc:
        raise ValueError(f"Invalid SQL syntax: {exc}") from exc

    if len(stmts) == 0:
        raise ValueError("SQL query must not be empty.")
    if len(stmts) != 1:
        raise PermissionError("Multiple SQL statements are not permitted in read-only mode.")
    if stmts[0].type != duckdb.StatementType.SELECT:
        raise PermissionError(
            f"Read-only SQL must be a SELECT statement, got '{stmts[0].type.name}'."
        )

    return stripped


def connect_readonly(
    db_path: str | Path,
    *,
    retries: int = 8,
    lock_timeout_seconds: float = 15.0,
) -> duckdb.DuckDBPyConnection:
    """Apply deployment thread/memory limits and coordinate cross-process lock across retries."""
    from quantour.ops.concurrency import duckdb_connection_config, process_duckdb_lock

    resolved = Path(db_path).expanduser().resolve()
    cfg = duckdb_connection_config()
    with process_duckdb_lock(resolved, exclusive=False, timeout_seconds=lock_timeout_seconds):
        last_exc: Exception | None = None
        for attempt in range(max(1, int(retries))):
            try:
                return duckdb.connect(str(resolved), read_only=True, config=cfg)
            except duckdb.IOException as exc:
                last_exc = exc
                msg = str(exc).lower()
                if ("lock" in msg or "busy" in msg) and attempt + 1 < retries:
                    time.sleep(0.08 * (attempt + 1))
                    continue
                raise
        raise duckdb.IOException(str(last_exc or f"Failed to open read-only DuckDB: {resolved}"))


class QuantourDatabase:
    """Thin, transparent DuckDB persistence wrapper with idempotent upserts and read-only mode."""

    def __init__(
        self, db_path: str | Path, *, read_only: bool = False, allow_local_sources: bool = True
    ) -> None:
        raw_path = str(db_path)
        self.read_only = bool(read_only)
        self.allow_local_sources = allow_local_sources
        self.db_path = Path(db_path)
        self._lock_stack: ExitStack | None = None

        if raw_path == ":memory:" or raw_path.startswith(":memory:"):
            if self.read_only:
                raise ValueError("Cannot open an in-memory DuckDB database with read_only=True.")
            self.conn = duckdb.connect(raw_path)
            self._writer_lock = None
            return

        from quantour.ops.concurrency import duckdb_connection_config, process_duckdb_lock

        resolved = self.db_path.expanduser().resolve()
        self._writer_lock = None
        if self.read_only:
            if not self.db_path.exists():
                raise FileNotFoundError(
                    f"DuckDB database does not exist for read-only access: {self.db_path}"
                )
            if self.db_path.is_dir():
                raise IsADirectoryError(
                    f"Expected a DuckDB database file, got directory: {self.db_path}"
                )
            stack = ExitStack()
            try:
                stack.enter_context(process_duckdb_lock(resolved, exclusive=False, timeout_seconds=15.0))
                cfg = duckdb_connection_config()
                conn: duckdb.DuckDBPyConnection | None = None
                last_exc: Exception | None = None
                for attempt in range(8):
                    try:
                        conn = duckdb.connect(str(resolved), read_only=True, config=cfg)
                        break
                    except duckdb.IOException as exc:
                        last_exc = exc
                        msg = str(exc).lower()
                        if ("lock" in msg or "busy" in msg) and attempt + 1 < 8:
                            time.sleep(0.08 * (attempt + 1))
                            continue
                        raise
                if conn is None:
                    raise duckdb.IOException(str(last_exc or f"Failed to open DuckDB: {resolved}"))
                self.conn = conn
                self._lock_stack = stack
            except Exception:
                stack.close()
                raise
        else:
            stack = ExitStack()
            try:
                resolved.parent.mkdir(parents=True, exist_ok=True)
                stack.enter_context(process_duckdb_lock(resolved, exclusive=True, timeout_seconds=20.0))
                cfg = duckdb_connection_config()
                conn = None
                last_exc = None
                for attempt in range(8):
                    try:
                        conn = duckdb.connect(str(resolved), config=cfg)
                        break
                    except duckdb.IOException as exc:
                        last_exc = exc
                        msg = str(exc).lower()
                        if ("lock" in msg or "busy" in msg) and attempt + 1 < 8:
                            time.sleep(0.08 * (attempt + 1))
                            continue
                        raise
                if conn is None:
                    raise duckdb.IOException(str(last_exc or f"Failed to open DuckDB: {resolved}"))
                self.conn = conn
                self._lock_stack = stack
            except Exception:
                stack.close()
                raise

    def _require_writable(self, operation: str) -> None:
        if self.read_only:
            raise PermissionError(
                f"Operation '{operation}' is not permitted on a read-only QuantourDatabase ({self.db_path})."
            )

    def close(self) -> None:
        try:
            if hasattr(self, "conn") and self.conn is not None:
                self.conn.close()
        finally:
            stack = getattr(self, "_lock_stack", None)
            if stack is not None:
                self._lock_stack = None
                stack.close()
            wlock = getattr(self, "_writer_lock", None)
            if wlock is not None:
                self._writer_lock = None
                wlock.release()

    def __enter__(self) -> QuantourDatabase:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def migrate_shared_warehouse_dimensions(
        self,
        *,
        manage_transaction: bool = True,
        simulate_failure_after_drop: bool = False,
    ) -> bool:
        """Upgrade legacy single-keyed metrics and non-null confidence constraints atomically."""
        self._require_writable("migrate_shared_warehouse_dimensions")
        tables = {row[0] for row in self.conn.execute("SHOW TABLES").fetchall()}
        if "metrics" not in tables or "observations" not in tables:
            self.conn.execute(TABLES_DDL)
            return False

        pk_rows = self.conn.execute(
            "SELECT constraint_column_names FROM duckdb_constraints() "
            "WHERE table_name = 'metrics' AND constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        has_single_metric_pk = bool(pk_rows and tuple(pk_rows[0][0]) == ("metric_id",))
        conf_not_null = self.conn.execute(
            "SELECT COUNT(*) FROM duckdb_constraints() "
            "WHERE table_name = 'observations' AND constraint_type = 'NOT NULL' "
            "AND list_contains(constraint_column_names, 'confidence_score')"
        ).fetchone()[0]
        needs_entity_periods = "entity_fiscal_periods" not in tables
        needs_context = "ingestion_observation_context" not in tables
        missing_ctx_cols: list[tuple[str, str]] = []
        if not needs_context:
            existing_ctx = {row[1] for row in self.conn.execute("PRAGMA table_info('ingestion_observation_context')").fetchall()}
            for cname, cdef in (
                ("accession", "accession VARCHAR"),
                ("taxonomy", "taxonomy VARCHAR"),
                ("concept", "concept VARCHAR"),
                ("source_url", "source_url VARCHAR"),
                ("source_sha256", "source_sha256 VARCHAR"),
            ):
                if cname not in existing_ctx:
                    missing_ctx_cols.append((cname, cdef))

        if not (has_single_metric_pk or conf_not_null > 0 or needs_entity_periods or needs_context or missing_ctx_cols):
            return False

        if manage_transaction:
            self.conn.execute("BEGIN TRANSACTION")
        try:
            for view_name, _ in reversed(VIEW_DDLS):
                self.conn.execute(f"DROP VIEW IF EXISTS {view_name}")

            if has_single_metric_pk or conf_not_null > 0:
                self.conn.execute("CREATE TEMP TABLE _mig_metrics AS SELECT * FROM metrics")
                self.conn.execute("CREATE TEMP TABLE _mig_observations AS SELECT * FROM observations")
                self.conn.execute("DROP TABLE observations")
                self.conn.execute("DROP TABLE metrics")
                if simulate_failure_after_drop:
                    raise RuntimeError("Simulated interruption after dropping legacy tables during migration.")
                self.conn.execute(TABLES_DDL)
                self.conn.execute(
                    """
                    INSERT INTO metrics (
                        metric_id, industry_id, metric_name, category, canonical_unit,
                        aggregation_method, comparability_notes, expected_min, expected_max
                    )
                    SELECT
                        metric_id, industry_id, metric_name, category, canonical_unit,
                        aggregation_method, comparability_notes, expected_min, expected_max
                    FROM _mig_metrics
                    """
                )
                self.conn.execute(
                    """
                    INSERT INTO observations (
                        observation_id, industry_id, company_id, period_id, metric_id, source_id,
                        raw_value, raw_unit, canonical_value, canonical_unit, reporting_scope,
                        scope_group, accounting_standard, extraction_method, source_page_number,
                        evidence_snippet, confidence_score, review_status, review_reason, ingested_at,
                        null_reason_type, transformation_factor, transformation_note, validation_status
                    )
                    SELECT
                        observation_id, industry_id, company_id, period_id, metric_id, source_id,
                        raw_value, raw_unit, canonical_value, canonical_unit, reporting_scope,
                        scope_group, accounting_standard, extraction_method, source_page_number,
                        evidence_snippet, confidence_score, review_status, review_reason, ingested_at,
                        null_reason_type, transformation_factor, transformation_note, validation_status
                    FROM _mig_observations
                    """
                )
                self.conn.execute("DROP TABLE _mig_observations")
                self.conn.execute("DROP TABLE _mig_metrics")
            else:
                self.conn.execute(TABLES_DDL)

            for _, cdef in missing_ctx_cols:
                self.conn.execute(f"ALTER TABLE ingestion_observation_context ADD COLUMN {cdef}")

            for _, view_sql in VIEW_DDLS:
                self.conn.execute(view_sql)

            if manage_transaction:
                self.conn.execute("COMMIT")
            return True
        except Exception:
            if manage_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def initialize_schema(self) -> None:
        """Create core tables and ordered Phase 1-3 views, upgrading legacy schemas safely."""
        self._require_writable("initialize_schema")
        existing_tables = {row[0] for row in self.conn.execute("SHOW TABLES").fetchall()}
        if "observations" in existing_tables:
            existing_obs_cols = {
                row[1] for row in self.conn.execute("PRAGMA table_info('observations')").fetchall()
            }
            phase2_obs_columns = (
                ("null_reason_type", "null_reason_type VARCHAR"),
                ("transformation_factor", "transformation_factor DOUBLE"),
                ("transformation_note", "transformation_note VARCHAR"),
                ("validation_status", "validation_status VARCHAR DEFAULT 'pending'"),
            )
            missing_cols = [
                col_def
                for col_name, col_def in phase2_obs_columns
                if col_name not in existing_obs_cols
            ]
            if missing_cols:
                for view_name, _ in reversed(VIEW_DDLS):
                    self.conn.execute(f"DROP VIEW IF EXISTS {view_name}")
                for col_def in missing_cols:
                    self.conn.execute(f"ALTER TABLE observations ADD COLUMN IF NOT EXISTS {col_def}")
            if "metrics" in existing_tables:
                self.migrate_shared_warehouse_dimensions()

        self.conn.execute(TABLES_DDL)
        existing_vi_cols = {
            row[1] for row in self.conn.execute("PRAGMA table_info('validation_issues')").fetchall()
        }
        if "industry_id" not in existing_vi_cols:
            self.conn.execute(
                "ALTER TABLE validation_issues ADD COLUMN industry_id VARCHAR DEFAULT 'telecom'"
            )
            self.conn.execute(
                "UPDATE validation_issues SET industry_id = 'telecom' WHERE industry_id IS NULL"
            )
        for _, view_sql in VIEW_DDLS:
            self.conn.execute(view_sql)

    def _upsert_many(
        self,
        table: str,
        columns: Sequence[str],
        pk_column: str | Sequence[str],
        rows: Sequence[tuple[Any, ...]],
        *,
        fk_columns: Sequence[str] = (),
    ) -> int:
        """Execute a FK-safe idempotent upsert for any single- or composite-PK table.

        DuckDB enforces foreign-key constraints by blocking updates that touch
        indexed FK columns on rows already referenced by child tables. By
        inserting new keys and updating only non-key payload columns on existing
        rows, repeated pipeline runs remain fully idempotent.
        """
        self._require_writable(f"_upsert_many({table})")
        if not rows:
            return 0
        pk_cols = (pk_column,) if isinstance(pk_column, str) else tuple(pk_column)
        pk_indices = [columns.index(col) for col in pk_cols]
        existing_pks = {
            tuple(row)
            for row in self.conn.execute(f"SELECT {', '.join(pk_cols)} FROM {table}").fetchall()
        }

        def _row_key(row: tuple[Any, ...]) -> tuple[Any, ...]:
            return tuple(row[idx] for idx in pk_indices)

        to_insert = [r for r in rows if _row_key(r) not in existing_pks]
        to_update = [r for r in rows if _row_key(r) in existing_pks]

        if to_insert:
            placeholders = ", ".join("?" for _ in columns)
            col_list = ", ".join(columns)
            self.conn.executemany(
                f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})",
                to_insert,
            )

        protected = {*pk_cols, *fk_columns}
        update_cols = [c for c in columns if c not in protected]
        if to_update and update_cols:
            set_clause = ", ".join(f"{c} = ?" for c in update_cols)
            where_clause = " AND ".join(f"{col} = ?" for col in pk_cols)
            update_sql = f"UPDATE {table} SET {set_clause} WHERE {where_clause}"
            reordered = [
                tuple(r[i] for i, c in enumerate(columns) if c not in protected) + _row_key(r)
                for r in to_update
            ]
            self.conn.executemany(update_sql, reordered)

        return len(rows)

    def upsert_industries(self, industries: Sequence[IndustrySpec]) -> int:
        self._require_writable("upsert_industries")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = [
            (i.industry_id, i.industry_name, i.description, i.default_currency, now)
            for i in industries
        ]
        return self._upsert_many(
            "industries",
            ("industry_id", "industry_name", "description", "default_currency", "created_at"),
            "industry_id",
            rows,
        )

    def upsert_companies(self, companies: Sequence[CompanySpec]) -> int:
        self._require_writable("upsert_companies")
        rows = [
            (
                c.company_id,
                c.industry_id,
                c.company_name,
                c.legal_entity_name,
                c.ticker,
                c.exchange,
                c.parent_company,
                c.reporting_fiscal_start_month,
                c.default_reporting_scope,
            )
            for c in companies
        ]
        return self._upsert_many(
            "companies",
            (
                "company_id",
                "industry_id",
                "company_name",
                "legal_entity_name",
                "ticker",
                "exchange",
                "parent_company",
                "reporting_fiscal_start_month",
                "default_reporting_scope",
            ),
            "company_id",
            rows,
            fk_columns=("industry_id",),
        )

    def upsert_periods(self, periods: Sequence[PeriodSpec]) -> int:
        self._require_writable("upsert_periods")
        rows = [
            (
                p.period_id,
                p.fiscal_period_code,
                p.fiscal_year,
                p.period_label,
                p.period_start_date,
                p.period_end_date,
                p.duration_days,
            )
            for p in periods
        ]
        return self._upsert_many(
            "reporting_periods",
            (
                "period_id",
                "fiscal_period_code",
                "fiscal_year",
                "period_label",
                "period_start_date",
                "period_end_date",
                "duration_days",
            ),
            "period_id",
            rows,
        )

    def upsert_metrics(self, metrics: Sequence[MetricSpec]) -> int:
        self._require_writable("upsert_metrics")
        rows = [
            (
                m.metric_id,
                m.industry_id,
                m.metric_name,
                m.category,
                m.canonical_unit,
                m.aggregation_method,
                m.comparability_notes,
                m.expected_min,
                m.expected_max,
            )
            for m in metrics
        ]
        return self._upsert_many(
            "metrics",
            (
                "metric_id",
                "industry_id",
                "metric_name",
                "category",
                "canonical_unit",
                "aggregation_method",
                "comparability_notes",
                "expected_min",
                "expected_max",
            ),
            ("industry_id", "metric_id"),
            rows,
            fk_columns=("industry_id",),
        )

    def upsert_entity_fiscal_periods(self, entity_periods: Sequence[tuple[str, PeriodSpec]]) -> int:
        """Persist entity-specific fiscal period metadata without mutating shared calendar quarters."""
        self._require_writable("upsert_entity_fiscal_periods")
        rows = [
            (
                company_id,
                p.period_id,
                p.fiscal_period_code,
                p.fiscal_year,
                p.period_label,
                p.period_start_date,
                p.period_end_date,
                p.duration_days,
            )
            for company_id, p in entity_periods
        ]
        return self._upsert_many(
            "entity_fiscal_periods",
            (
                "company_id",
                "period_id",
                "fiscal_period_code",
                "fiscal_year",
                "period_label",
                "fiscal_start_date",
                "fiscal_end_date",
                "duration_days",
            ),
            ("company_id", "period_id"),
            rows,
            fk_columns=("company_id", "period_id"),
        )

    def upsert_sources(
        self,
        sources: Sequence[SourceSpec],
        download_records: dict[str, DownloadRecord] | None = None,
    ) -> int:
        self._require_writable("upsert_sources")
        records = download_records or {}
        rows = []
        for s in sources:
            dl = records.get(s.source_id)
            status = dl.download_status if dl else ("not_published" if s.expected_status == "not_published" else "pending")
            rows.append(
                (
                    s.source_id,
                    s.industry_id,
                    s.company_id,
                    s.period_id,
                    s.source_type,
                    s.publisher,
                    s.title,
                    s.document_url,
                    s.landing_page_url,
                    s.publication_date,
                    s.expected_status,
                    status,
                    dl.http_status if dl else None,
                    dl.local_path if dl else None,
                    dl.sha256_checksum if dl else None,
                    dl.file_size_bytes if dl else None,
                    dl.page_count if dl else None,
                    dl.downloaded_at.replace(tzinfo=None) if dl and dl.downloaded_at else None,
                    dl.error_message if dl and dl.error_message else s.notes,
                )
            )
        return self._upsert_many(
            "sources",
            (
                "source_id",
                "industry_id",
                "company_id",
                "period_id",
                "source_type",
                "publisher",
                "title",
                "document_url",
                "landing_page_url",
                "publication_date",
                "expected_status",
                "download_status",
                "http_status",
                "local_path",
                "sha256_checksum",
                "file_size_bytes",
                "page_count",
                "downloaded_at",
                "notes",
            ),
            "source_id",
            rows,
            fk_columns=("industry_id", "company_id", "period_id"),
        )

    def upsert_observations(self, observations: Sequence[ObservationRecord]) -> int:
        self._require_writable("upsert_observations")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = [
            (
                o.observation_id,
                o.industry_id,
                o.company_id,
                o.period_id,
                o.metric_id,
                o.source_id,
                o.raw_value,
                o.raw_unit,
                o.canonical_value,
                o.canonical_unit,
                o.reporting_scope,
                o.scope_group,
                o.accounting_standard,
                o.extraction_method,
                o.source_page_number,
                o.evidence_snippet,
                o.confidence_score,
                o.review_status,
                o.review_reason,
                (o.ingested_at.replace(tzinfo=None) if o.ingested_at else now),
                o.null_reason_type,
                o.transformation_factor,
                o.transformation_note,
                o.validation_status,
            )
            for o in observations
        ]
        return self._upsert_many(
            "observations",
            (
                "observation_id",
                "industry_id",
                "company_id",
                "period_id",
                "metric_id",
                "source_id",
                "raw_value",
                "raw_unit",
                "canonical_value",
                "canonical_unit",
                "reporting_scope",
                "scope_group",
                "accounting_standard",
                "extraction_method",
                "source_page_number",
                "evidence_snippet",
                "confidence_score",
                "review_status",
                "review_reason",
                "ingested_at",
                "null_reason_type",
                "transformation_factor",
                "transformation_note",
                "validation_status",
            ),
            "observation_id",
            rows,
            fk_columns=("industry_id", "company_id", "period_id", "metric_id", "source_id"),
        )

    def replace_industry_observations(
        self, industry_id: str, observations: Sequence[ObservationRecord]
    ) -> int:
        """Replace all observations for `industry_id` cleanly so stale rows never linger."""
        self._require_writable("replace_industry_observations")
        self.conn.execute(
            "DELETE FROM observations WHERE industry_id = ?", [industry_id]
        )
        return self.upsert_observations(observations)

    def replace_validation_issues(
        self,
        issues: Sequence[ValidationIssue],
        *,
        industry_id: str | None = None,
    ) -> int:
        """Store the latest validation run findings cleanly, scoped per industry when specified."""
        self._require_writable("replace_validation_issues")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if industry_id:
            self.conn.execute(
                "DELETE FROM validation_issues WHERE industry_id = ?",
                [industry_id],
            )
            max_seq_row = self.conn.execute(
                "SELECT COALESCE(MAX(issue_seq), 0) FROM validation_issues"
            ).fetchone()
            base_seq = int(max_seq_row[0]) if max_seq_row else 0
        else:
            self.conn.execute("DELETE FROM validation_issues")
            base_seq = 0
        if not issues:
            return 0
        target_industry = industry_id or "telecom"
        rows = [
            (
                base_seq + idx + 1,
                target_industry,
                now,
                issue.rule_id,
                issue.severity,
                issue.category,
                issue.entity_ref,
                issue.message,
                json.dumps(issue.details, sort_keys=True),
            )
            for idx, issue in enumerate(issues)
        ]
        self.conn.executemany(
            """
            INSERT INTO validation_issues (
                issue_seq, industry_id, run_timestamp, rule_id, severity, category,
                entity_ref, message, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        return len(rows)

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> duckdb.DuckDBPyConnection:
        """Execute a SQL statement (strictly validated read-only SELECT/WITH when read_only=True)."""
        if self.read_only:
            sql = validate_readonly_sql(sql)
        if params:
            return self.conn.execute(sql, list(params))
        return self.conn.execute(sql)

    def query_df(self, sql: str, params: Sequence[Any] | None = None) -> pd.DataFrame:
        """Run a read query and return a Pandas DataFrame."""
        return self.execute(sql, params).df()
