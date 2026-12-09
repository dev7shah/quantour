"""Typed Pydantic v2 records and contracts for Part 3 Regulatory & Macroeconomic Intelligence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ObservationFrequency = Literal[
    "daily",
    "weekly",
    "fortnightly",
    "monthly",
    "quarterly",
    "annual",
    "event_driven",
]
StockOrFlow = Literal["stock", "flow", "rate", "ratio", "index", "price", "event"]
RevisionStatus = Literal["original", "provisional", "revised", "methodology_break", "restated"]
ValidationStatus = Literal["valid", "quarantined", "needs_review", "missing"]
FreshnessState = Literal[
    "recently_updated",
    "awaiting_scheduled_publication",
    "cached",
    "delayed_publication",
    "partial_coverage",
    "stale",
    "unavailable",
    "disabled",
    "error",
]
MissingReason = Literal[
    "non_publication_day",
    "scheduled_reporting_gap",
    "missing_source_record",
    "unavailable_historical_period",
    "failed_acquisition",
    "structural_methodology_break",
]


class RegulatoryBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegulatorySeriesSpec(RegulatoryBase):
    series_id: str
    official_series_id: str
    display_name: str
    description: str
    category: str
    sub_category: str = ""
    institution: str
    provider_id: str
    observation_frequency: ObservationFrequency
    expected_publication_frequency: ObservationFrequency
    original_unit: str
    canonical_unit: str
    unit_scale: float = 1.0
    currency: str | None = None
    geographic_scope: str = "India"
    reporting_scope: str
    seasonal_adjustment: str = "unadjusted"
    aggregation_semantics: str = "period_end"
    stock_or_flow: StockOrFlow
    sign_convention: str | None = None
    hierarchy_parent_id: str | None = None
    hierarchy_level: int = 0
    is_rollup_parent: bool = False
    historical_coverage: str = ""
    expected_lag_days: int = 7
    methodology_version: str = "v1"
    source_url: str
    acquisition_config: dict[str, Any] = Field(default_factory=dict)
    revision_policy: str = "latest_official_revision"
    validation_rules: dict[str, Any] = Field(default_factory=dict)
    license_class: str = "official_public_regulatory"
    deployment_eligible: bool = True
    notes: str | None = None


class RegulatoryObservationRecord(RegulatoryBase):
    observation_id: str
    series_id: str
    category: str
    observation_date: date
    period_id: str
    observation_frequency: ObservationFrequency
    entity_scope: str = "system"
    operator_id: str | None = None
    geography_id: str = "IN"
    access_technology: str | None = None
    reporting_scope: str
    original_value: float | None = None
    canonical_value: float | None = None
    original_unit: str
    canonical_unit: str
    scaling_factor: float = 1.0
    sign_convention: str | None = None
    publication_date: date | None = None
    acquired_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source_institution: str
    source_provider: str
    source_url: str
    source_document_id: str | None = None
    source_page_number: int | None = None
    table_reference: str | None = None
    methodology_version: str = "v1"
    revision_number: int = 1
    revision_status: RevisionStatus = "original"
    is_latest_revision: bool = True
    validation_status: ValidationStatus = "valid"
    quarantine_reason: str | None = None
    checksum_sha256: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class MonetaryPolicyEventRecord(RegulatoryBase):
    event_id: str
    meeting_reference: str | None = None
    event_type: Literal[
        "mpc_resolution",
        "governor_statement",
        "mpc_minutes",
        "policy_rate_change",
        "stance_change",
        "regulatory_circular",
        "scheduled_meeting",
    ]
    policy_instrument: str
    announcement_date: date
    effective_date: date
    previous_rate: float | None = None
    new_rate: float | None = None
    change_bps: float | None = None
    stance: str | None = None
    confirmation_status: Literal["confirmed", "tentative", "completed", "cancelled"] = "confirmed"
    title: str
    summary: str = ""
    source_institution: str = "Reserve Bank of India"
    source_url: str
    pdf_url: str | None = None
    document_id: str | None = None
    checksum_sha256: str | None = None
    revision_status: RevisionStatus = "original"
    acquired_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)


class RegulatoryDocumentRecord(RegulatoryBase):
    document_id: str
    provider: str
    institution: str
    category: str
    document_type: str
    title: str
    period_id: str | None = None
    publication_date: date | None = None
    source_url: str
    local_path: str | None = None
    sha256: str | None = None
    file_size_bytes: int | None = None
    page_count: int | None = None
    lifecycle_status: Literal[
        "discovered",
        "registered",
        "downloaded",
        "checksum_verified",
        "extracted",
        "chunked",
        "indexed",
        "failed",
        "superseded",
    ] = "discovered"
    methodology_version: str = "v1"
    error_message: str | None = None
    updated_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RegulatoryFreshnessRecord(RegulatoryBase):
    category: str
    provider_id: str
    display_name: str
    latest_observation_date: date | None = None
    latest_publication_date: date | None = None
    latest_successful_acquisition_utc: datetime | None = None
    last_attempted_acquisition_utc: datetime | None = None
    expected_publication_frequency: ObservationFrequency
    observed_lag_days: int | None = None
    observation_count: int = 0
    valid_count: int = 0
    quarantined_count: int = 0
    freshness_state: FreshnessState = "unavailable"
    note: str = ""


class RegulatoryProviderHealth(RegulatoryBase):
    provider_id: str
    display_name: str
    official_source: str
    status: Literal["operational", "partial", "blocked", "degraded", "unconfigured", "manual_only"] = "operational"
    acquisition_methods: list[str] = Field(default_factory=list)
    supported_categories: list[str] = Field(default_factory=list)
    limitations: str = ""
    last_checked_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True)
class RegulatoryFetchResult:
    provider_id: str
    category: str
    observations: list[RegulatoryObservationRecord] = field(default_factory=list)
    policy_events: list[MonetaryPolicyEventRecord] = field(default_factory=list)
    documents: list[RegulatoryDocumentRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    succeeded_datasets: set[str] = field(default_factory=set)
    failed_datasets: set[str] = field(default_factory=set)
    dataset_errors: dict[str, str] = field(default_factory=dict)
    requests_made: int = 0

    def mark_succeeded(self, dataset: str) -> None:
        self.succeeded_datasets.add(dataset)
        self.failed_datasets.discard(dataset)
        self.dataset_errors.pop(dataset, None)

    def mark_failed(self, dataset: str, error: str) -> None:
        self.failed_datasets.add(dataset)
        self.succeeded_datasets.discard(dataset)
        self.dataset_errors[dataset] = error
