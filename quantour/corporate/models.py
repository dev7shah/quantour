"""Typed Pydantic v2 models for Quantour Corporate Intelligence (Part 2)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EntityKind = Literal[
    "listed_company",
    "parent_company",
    "subsidiary",
    "operating_company",
    "listed_security",
    "financial_reporting_entity",
    "regulatory_reporting_entity",
]

RelationshipType = Literal[
    "parent_of",
    "subsidiary_of",
    "operating_unit_of",
    "reporting_proxy_for",
    "listed_instrument_for",
]

CapabilityStatus = Literal[
    "supported",
    "partial",
    "manual_import_only",
    "blocked_403",
    "unsupported",
]

ClassificationStatus = Literal["classified", "multi_label", "unresolved"]

MaterialityCategory = Literal[
    "financial_results",
    "major_capital_restructuring",
    "material_acquisition_or_divestiture",
    "significant_regulatory_disclosure",
    "corporate_action",
    "governance_change",
    "material_disclosure",
    "routine_administrative",
    "unresolved",
]

MatchKind = Literal[
    "identical_source",
    "duplicate_document",
    "cross_exchange_equivalent",
    "related_disclosure",
    "revised_announcement",
    "follow_up",
]

ConfirmationStatus = Literal[
    "confirmed",
    "tentative",
    "estimated",
    "completed",
    "rescheduled",
    "cancelled",
    "unavailable",
]

DocumentLifecycleStatus = Literal[
    "discovered",
    "registered",
    "download_pending",
    "downloaded",
    "checksum_verified",
    "extraction_pending",
    "extracted",
    "metadata_validated",
    "chunked",
    "indexed",
    "duplicate",
    "skipped",
    "failed",
    "quarantined",
    "superseded",
]

ActionType = Literal[
    "interim_dividend",
    "final_dividend",
    "special_dividend",
    "dividend",
    "stock_split",
    "reverse_split",
    "bonus_issue",
    "rights_issue",
    "buyback",
    "merger",
    "demerger",
    "capital_reduction",
    "identifier_change",
    "other",
]

NormalizedCategory = Literal[
    "financial_results",
    "earnings_release",
    "earnings_call",
    "investor_presentation",
    "annual_report",
    "board_meeting",
    "board_outcome",
    "governance",
    "management_change",
    "acquisition",
    "divestiture",
    "merger",
    "financing",
    "credit_rating",
    "dividend",
    "stock_split",
    "bonus_issue",
    "rights_issue",
    "buyback",
    "shareholding",
    "regulatory",
    "litigation",
    "operational_update",
    "material_disclosure",
    "other",
]


class CorporateBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CorporateEntitySpec(CorporateBase):
    entity_id: str
    company_id: str
    fundamental_company_id: str | None = None
    legal_name: str
    display_name: str
    entity_kind: EntityKind
    nse_symbol: str | None = None
    bse_code: str | None = None
    isin: str | None = None
    historical_isins: list[str] = Field(default_factory=list)
    cin: str | None = None
    sec_cik: str | None = None
    industry: str
    subindustry: str = ""
    official_website: str | None = None
    ir_website: str | None = None
    ir_feeds: list[str] = Field(default_factory=list)
    financial_year_end: str = "March 31"
    reporting_currency: str = "INR"
    accounting_standard: str = "Ind AS"
    available_scopes: list[str] = Field(default_factory=list)
    listing_status: str = "unknown"
    instrument_id: str | None = None
    market_symbol: str | None = None
    aliases: list[str] = Field(default_factory=list)
    notes: str | None = None
    source_attribution: str


class EntityRelationshipSpec(CorporateBase):
    relationship_id: str
    source_entity_id: str
    target_entity_id: str
    relationship_type: RelationshipType
    ownership_note: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    source_attribution: str
    is_active: bool = True


class EntityIdentityRevision(CorporateBase):
    revision_id: str
    entity_id: str
    field_name: str
    old_value: str | None = None
    new_value: str | None = None
    effective_date: str | None = None
    source_attribution: str


class ProviderConfigSpec(CorporateBase):
    provider_id: str
    display_name: str
    official_source: str
    enabled: bool = True
    auth_required: bool = False
    acquisition_methods: list[str] = Field(default_factory=list)
    allowed_hosts: list[str] = Field(default_factory=list)
    supported_capabilities: dict[str, CapabilityStatus] = Field(default_factory=dict)
    rate_limit_rps: float = 1.0
    timeout_seconds: int = 15
    max_retries: int = 3
    historical_coverage: str = ""
    license_class: str
    restricted: bool = True
    redistribution_verified: bool = False
    deployment_eligible: bool = False
    source_attribution: str
    notes: str | None = None


class AttachmentRef(CorporateBase):
    url: str | None = None
    local_path: str | None = None
    file_format: str = "pdf"
    file_size_bytes: int | None = None
    sha256: str | None = None
    title: str | None = None
    attachment_kind: str = "primary"


class CorporateAnnouncementRecord(CorporateBase):
    announcement_id: str
    entity_id: str
    company_id: str
    instrument_id: str | None = None
    provider: str
    exchange: str
    original_source_id: str
    original_title: str
    normalized_title: str
    original_category: str
    normalized_category: NormalizedCategory
    multi_label_categories: list[NormalizedCategory] = Field(default_factory=list)
    classification_status: ClassificationStatus = "classified"
    classification_rule_version: str = "1.0.0"
    publication_timestamp_utc: datetime
    publication_timestamp_exchange: str
    source_timezone: str = "Asia/Kolkata"
    event_date: date | None = None
    first_discovered_at_utc: datetime
    acquired_at_utc: datetime
    last_updated_at_utc: datetime
    original_description: str | None = None
    source_url: str | None = None
    attachment_count: int = 0
    attachments: list[AttachmentRef] = Field(default_factory=list)
    document_hashes: list[str] = Field(default_factory=list)
    language: str = "en"
    reporting_period: str | None = None
    reporting_scope: str | None = None
    materiality: MaterialityCategory = "material_disclosure"
    materiality_note: str = "Rule-based Quantour classification; not an official regulatory assessment."
    revision_status: str = "original"
    related_announcement_ids: list[str] = Field(default_factory=list)
    canonical_event_id: str | None = None
    processing_status: str = "discovered"
    acquisition_status: str = "acquired"
    validation_status: str = "validated"
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class CorporateEventRecord(CorporateBase):
    event_id: str
    entity_id: str
    company_id: str
    instrument_id: str | None = None
    event_type: str
    primary_category: NormalizedCategory
    categories: list[NormalizedCategory] = Field(default_factory=list)
    materiality: MaterialityCategory
    canonical_title: str
    publication_timestamp_utc: datetime
    publication_timestamp_exchange: str
    event_date: date | None = None
    reporting_period: str | None = None
    reporting_scope: str | None = None
    reconciliation_confidence: float = 1.0
    review_status: Literal["auto_reconciled", "needs_review", "verified"] = "auto_reconciled"
    source_count: int = 1
    providers: list[str] = Field(default_factory=list)
    dedup_match_reason: str = "primary_discovery"
    event_group_id: str | None = None
    primary_source_url: str | None = None
    attachment_count: int = 0


class CorporateEventSourceLink(CorporateBase):
    event_id: str
    announcement_id: str
    provider: str
    match_kind: MatchKind
    confidence: float = 1.0
    notes: str | None = None


class EarningsReleaseRecord(CorporateBase):
    release_id: str
    entity_id: str
    company_id: str
    financial_year: str
    fiscal_quarter: str
    calendar_period: str
    period_start: date | None = None
    period_end: date | None = None
    announcement_date: date | None = None
    publication_timestamp_utc: datetime | None = None
    reporting_scope: str
    audit_status: Literal["audited", "unaudited", "limited_review", "unknown"] = "unknown"
    accounting_standard: str
    associated_announcement_ids: list[str] = Field(default_factory=list)
    associated_document_ids: list[str] = Field(default_factory=list)
    extraction_status: str = "discovered"
    ingestion_status: str = "pending"
    rag_indexing_status: str = "pending"
    source_provenance: list[dict[str, Any]] = Field(default_factory=list)
    revision_status: Literal["original", "revised"] = "original"
    prior_release_id: str | None = None


class EarningsCalendarEventRecord(CorporateBase):
    calendar_event_id: str
    entity_id: str
    company_id: str
    event_type: Literal["board_meeting", "earnings_release", "earnings_call", "investor_conference", "agm", "egm", "other"]
    title: str
    scheduled_date: date
    scheduled_time: str | None = None
    timezone_name: str = "Asia/Kolkata"
    reporting_period: str | None = None
    confirmation_status: ConfirmationStatus = "confirmed"
    announcement_source: str
    source_url: str | None = None
    methodology_note: str | None = None
    actual_occurrence_utc: datetime | None = None
    associated_document_ids: list[str] = Field(default_factory=list)
    cancellation_status: str | None = None
    rescheduling_history: list[dict[str, Any]] = Field(default_factory=list)


class CorporateActionRecord(CorporateBase):
    action_id: str
    entity_id: str
    company_id: str
    instrument_id: str | None = None
    action_type: ActionType
    original_description: str
    announcement_date: date | None = None
    ex_date: date | None = None
    record_date: date | None = None
    effective_date: date | None = None
    payment_date: date | None = None
    dividend_amount: float | None = None
    dividend_currency: str | None = None
    face_value: float | None = None
    split_numerator: float | None = None
    split_denominator: float | None = None
    bonus_ratio: str | None = None
    rights_ratio: str | None = None
    rights_subscription_price: float | None = None
    buyback_price: float | None = None
    buyback_method: str | None = None
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    primary_provider: str
    confirmation_status: ConfirmationStatus = "confirmed"
    revision_status: Literal["original", "revised", "cancelled"] = "original"
    validation_status: Literal["valid", "warning", "quarantined"] = "valid"
    validation_notes: list[str] = Field(default_factory=list)


class CorporateDocumentRecord(CorporateBase):
    document_id: str
    entity_id: str
    company_id: str
    provider: str
    document_type: str
    file_format: Literal["pdf", "xbrl", "xml", "html", "xlsx", "csv", "txt"]
    title: str
    source_url: str | None = None
    local_path: str | None = None
    sha256: str | None = None
    file_size_bytes: int | None = None
    page_count: int | None = None
    has_page_numbers: bool = False
    publication_date: date | None = None
    reporting_period: str | None = None
    reporting_scope: str | None = None
    corporate_event_id: str | None = None
    announcement_id: str | None = None
    lifecycle_status: DocumentLifecycleStatus = "discovered"
    chunk_count: int = 0
    supersedes_document_id: str | None = None
    error_message: str | None = None
    acquired_at_utc: datetime | None = None
    processed_at_utc: datetime | None = None


class ProviderHealthStatus(CorporateBase):
    provider_id: str
    status: Literal["healthy", "blocked_403", "degraded", "disabled", "unconfigured", "manual_only"]
    http_status: int | None = None
    checked_at_utc: datetime
    message: str
    capabilities: dict[str, CapabilityStatus] = Field(default_factory=dict)
