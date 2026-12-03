"""Core domain data structures shared across Quantour modules.

These lightweight dataclasses define the contract between the industry-agnostic
core engine (`quantour.core`) and modular industry adapters (`quantour.industries`).
Using standard-library dataclasses keeps the codebase transparent and avoids
heavy framework dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class IndustrySpec:
    """Metadata describing a supported industry vertical."""

    industry_id: str
    industry_name: str
    description: str
    default_currency: str = "INR"


@dataclass(frozen=True)
class CompanySpec:
    """Metadata for a benchmarked company within an industry."""

    company_id: str
    industry_id: str
    company_name: str
    legal_entity_name: str
    ticker: str | None
    exchange: str | None
    parent_company: str | None
    reporting_fiscal_start_month: int
    default_reporting_scope: str


@dataclass(frozen=True)
class PeriodSpec:
    """Canonical reporting period definition across calendar and fiscal views."""

    period_id: str  # e.g., "2025-Q2" (calendar quarter matching June 30, 2025)
    fiscal_period_code: str  # e.g., "Q1_FY26"
    fiscal_year: str  # e.g., "FY26"
    period_label: str  # e.g., "Apr-Jun 2025 (Q1 FY26)"
    period_start_date: date
    period_end_date: date
    duration_days: int


@dataclass(frozen=True)
class MetricSpec:
    """Canonical definition of an industry metric, its unit, and sanity bounds."""

    metric_id: str
    industry_id: str
    metric_name: str
    category: str  # e.g., "financial", "operational", "regulatory_market"
    canonical_unit: str
    aggregation_method: str  # e.g., "flow_sum", "point_in_time", "ratio", "share_percent"
    comparability_notes: str
    expected_min: float | None = None
    expected_max: float | None = None


@dataclass(frozen=True)
class SourceSpec:
    """Manifest entry for an official primary or regulatory document."""

    source_id: str
    industry_id: str
    company_id: str | None  # None for industry-wide regulatory reports (e.g., TRAI)
    period_id: str
    source_type: str
    publisher: str
    title: str
    document_url: str | None  # None only when genuinely not yet published
    landing_page_url: str
    publication_date: date | None
    local_relative_path: str | None
    expected_status: str = "available"  # "available" | "not_published" | "restricted"
    notes: str = ""


@dataclass
class DownloadRecord:
    """Result of attempting to fetch and verify a source document."""

    source_id: str
    download_status: str  # "downloaded" | "cached" | "failed" | "blocked" | "not_published"
    http_status: int | None = None
    local_path: str | None = None
    sha256_checksum: str | None = None
    file_size_bytes: int | None = None
    page_count: int | None = None
    downloaded_at: datetime | None = None
    error_message: str | None = None


@dataclass
class StagedPage:
    """Page-level extracted text and tables persisted to data/staging/."""

    source_id: str
    page_number: int  # 1-indexed
    text: str
    tables: list[list[list[str]]] = field(default_factory=list)
    char_count: int = 0
    table_count: int = 0


@dataclass
class ObservationRecord:
    """Single auditable metric observation with unit, scope, and provenance."""

    observation_id: str
    industry_id: str
    company_id: str
    period_id: str
    metric_id: str
    source_id: str
    raw_value: str | None
    raw_unit: str | None
    canonical_value: float | None
    canonical_unit: str
    reporting_scope: str
    scope_group: str
    accounting_standard: str
    extraction_method: str
    source_page_number: int | None
    evidence_snippet: str | None
    confidence_score: float | None
    review_status: str  # "verified" | "needs_review" | "missing"
    review_reason: str = ""
    ingested_at: datetime | None = None
    null_reason_type: str | None = None  # None | "zero" | "unknown_not_disclosed" | "not_applicable"
    transformation_factor: float | None = None
    transformation_note: str = ""
    validation_status: str = "pending"  # "valid" | "quarantined" | "missing" | "pending"


@dataclass(frozen=True)
class ValidationIssue:
    """Structured data-quality or comparability finding produced by validation."""

    rule_id: str
    severity: str  # "ERROR" | "WARNING" | "INFO"
    category: str  # "duplicate" | "missing" | "unit" | "scope" | "provenance" | "bounds" | "review"
    entity_ref: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
