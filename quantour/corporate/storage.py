"""Isolated DuckDB persistence layer for Quantour Corporate Intelligence."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator

import duckdb

from quantour.corporate.models import (
    AttachmentRef,
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    CorporateDocumentRecord,
    CorporateEntitySpec,
    CorporateEventRecord,
    CorporateEventSourceLink,
    EarningsCalendarEventRecord,
    EarningsReleaseRecord,
    EntityIdentityRevision,
    EntityRelationshipSpec,
)
from quantour.corporate.registry import CorporateRegistry, get_corporate_registry
from quantour.ops.concurrency import duckdb_connection, get_path_lock
from quantour.ops.paths import default_corporate_db_path, default_corporate_docs_dir

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CORPORATE_DB_PATH = default_corporate_db_path()
DEFAULT_CORPORATE_DOCS_DIR = default_corporate_docs_dir()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS corporate_entities (
    entity_id VARCHAR PRIMARY KEY,
    company_id VARCHAR NOT NULL,
    fundamental_company_id VARCHAR,
    legal_name VARCHAR NOT NULL,
    display_name VARCHAR NOT NULL,
    entity_kind VARCHAR NOT NULL,
    nse_symbol VARCHAR,
    bse_code VARCHAR,
    isin VARCHAR,
    historical_isins_json VARCHAR NOT NULL,
    cin VARCHAR,
    sec_cik VARCHAR,
    industry VARCHAR NOT NULL,
    subindustry VARCHAR NOT NULL,
    official_website VARCHAR,
    ir_website VARCHAR,
    financial_year_end VARCHAR NOT NULL,
    reporting_currency VARCHAR NOT NULL,
    accounting_standard VARCHAR NOT NULL,
    available_scopes_json VARCHAR NOT NULL,
    listing_status VARCHAR NOT NULL,
    instrument_id VARCHAR,
    market_symbol VARCHAR,
    source_attribution VARCHAR NOT NULL,
    updated_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_relationships (
    relationship_id VARCHAR PRIMARY KEY,
    source_entity_id VARCHAR NOT NULL,
    target_entity_id VARCHAR NOT NULL,
    relationship_type VARCHAR NOT NULL,
    ownership_note VARCHAR,
    effective_from VARCHAR,
    effective_to VARCHAR,
    source_attribution VARCHAR NOT NULL,
    is_active BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_identity_revisions (
    revision_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    field_name VARCHAR NOT NULL,
    old_value VARCHAR,
    new_value VARCHAR,
    effective_date VARCHAR,
    source_attribution VARCHAR NOT NULL,
    recorded_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_announcements (
    announcement_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    instrument_id VARCHAR,
    provider VARCHAR NOT NULL,
    exchange VARCHAR NOT NULL,
    original_source_id VARCHAR NOT NULL,
    original_title VARCHAR NOT NULL,
    normalized_title VARCHAR NOT NULL,
    original_category VARCHAR NOT NULL,
    normalized_category VARCHAR NOT NULL,
    multi_label_categories_json VARCHAR NOT NULL,
    classification_status VARCHAR NOT NULL,
    classification_rule_version VARCHAR NOT NULL,
    publication_timestamp_utc TIMESTAMPTZ NOT NULL,
    publication_timestamp_exchange VARCHAR NOT NULL,
    source_timezone VARCHAR NOT NULL,
    event_date DATE,
    first_discovered_at_utc TIMESTAMPTZ NOT NULL,
    acquired_at_utc TIMESTAMPTZ NOT NULL,
    last_updated_at_utc TIMESTAMPTZ NOT NULL,
    original_description VARCHAR,
    source_url VARCHAR,
    attachment_count INTEGER NOT NULL,
    attachments_json VARCHAR NOT NULL,
    document_hashes_json VARCHAR NOT NULL,
    language VARCHAR NOT NULL,
    reporting_period VARCHAR,
    reporting_scope VARCHAR,
    materiality VARCHAR NOT NULL,
    revision_status VARCHAR NOT NULL,
    related_announcement_ids_json VARCHAR NOT NULL,
    canonical_event_id VARCHAR,
    processing_status VARCHAR NOT NULL,
    acquisition_status VARCHAR NOT NULL,
    validation_status VARCHAR NOT NULL,
    raw_payload_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_events (
    event_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    instrument_id VARCHAR,
    event_type VARCHAR NOT NULL,
    primary_category VARCHAR NOT NULL,
    categories_json VARCHAR NOT NULL,
    materiality VARCHAR NOT NULL,
    canonical_title VARCHAR NOT NULL,
    publication_timestamp_utc TIMESTAMPTZ NOT NULL,
    publication_timestamp_exchange VARCHAR NOT NULL,
    event_date DATE,
    reporting_period VARCHAR,
    reporting_scope VARCHAR,
    reconciliation_confidence DOUBLE NOT NULL,
    review_status VARCHAR NOT NULL,
    source_count INTEGER NOT NULL,
    providers_json VARCHAR NOT NULL,
    dedup_match_reason VARCHAR NOT NULL,
    event_group_id VARCHAR,
    primary_source_url VARCHAR,
    attachment_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_event_sources (
    event_id VARCHAR NOT NULL,
    announcement_id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    match_kind VARCHAR NOT NULL,
    confidence DOUBLE NOT NULL,
    notes VARCHAR,
    PRIMARY KEY (event_id, announcement_id)
);

CREATE TABLE IF NOT EXISTS earnings_releases (
    release_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    financial_year VARCHAR NOT NULL,
    fiscal_quarter VARCHAR NOT NULL,
    calendar_period VARCHAR NOT NULL,
    period_start DATE,
    period_end DATE,
    announcement_date DATE,
    publication_timestamp_utc TIMESTAMPTZ,
    reporting_scope VARCHAR NOT NULL,
    audit_status VARCHAR NOT NULL,
    accounting_standard VARCHAR NOT NULL,
    associated_announcement_ids_json VARCHAR NOT NULL,
    associated_document_ids_json VARCHAR NOT NULL,
    extraction_status VARCHAR NOT NULL,
    ingestion_status VARCHAR NOT NULL,
    rag_indexing_status VARCHAR NOT NULL,
    source_provenance_json VARCHAR NOT NULL,
    revision_status VARCHAR NOT NULL,
    prior_release_id VARCHAR
);

CREATE TABLE IF NOT EXISTS earnings_calendar (
    calendar_event_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    event_type VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    scheduled_date DATE NOT NULL,
    scheduled_time VARCHAR,
    timezone_name VARCHAR NOT NULL,
    reporting_period VARCHAR,
    confirmation_status VARCHAR NOT NULL,
    announcement_source VARCHAR NOT NULL,
    source_url VARCHAR,
    methodology_note VARCHAR,
    actual_occurrence_utc TIMESTAMPTZ,
    associated_document_ids_json VARCHAR NOT NULL,
    cancellation_status VARCHAR,
    rescheduling_history_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_actions (
    action_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    instrument_id VARCHAR,
    action_type VARCHAR NOT NULL,
    original_description VARCHAR NOT NULL,
    announcement_date DATE,
    ex_date DATE,
    record_date DATE,
    effective_date DATE,
    payment_date DATE,
    dividend_amount DOUBLE,
    dividend_currency VARCHAR,
    face_value DOUBLE,
    split_numerator DOUBLE,
    split_denominator DOUBLE,
    bonus_ratio VARCHAR,
    rights_ratio VARCHAR,
    rights_subscription_price DOUBLE,
    buyback_price DOUBLE,
    buyback_method VARCHAR,
    source_references_json VARCHAR NOT NULL,
    primary_provider VARCHAR NOT NULL,
    confirmation_status VARCHAR NOT NULL,
    revision_status VARCHAR NOT NULL,
    validation_status VARCHAR NOT NULL,
    validation_notes_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS source_documents (
    document_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    company_id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    document_type VARCHAR NOT NULL,
    file_format VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    source_url VARCHAR,
    local_path VARCHAR,
    sha256 VARCHAR,
    file_size_bytes BIGINT,
    page_count INTEGER,
    has_page_numbers BOOLEAN NOT NULL,
    publication_date DATE,
    reporting_period VARCHAR,
    reporting_scope VARCHAR,
    corporate_event_id VARCHAR,
    announcement_id VARCHAR,
    lifecycle_status VARCHAR NOT NULL,
    chunk_count INTEGER NOT NULL,
    supersedes_document_id VARCHAR,
    error_message VARCHAR,
    acquired_at_utc TIMESTAMPTZ,
    processed_at_utc TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS disclosure_acquisition_runs (
    run_id VARCHAR PRIMARY KEY,
    operation VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    entity_id VARCHAR,
    status VARCHAR NOT NULL,
    announcements_discovered INTEGER NOT NULL,
    events_reconciled INTEGER NOT NULL,
    actions_upserted INTEGER NOT NULL,
    documents_registered INTEGER NOT NULL,
    started_at_utc TIMESTAMPTZ NOT NULL,
    finished_at_utc TIMESTAMPTZ,
    error_message VARCHAR,
    details_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS disclosure_acquisition_cursors (
    provider VARCHAR NOT NULL,
    entity_id VARCHAR NOT NULL,
    dataset VARCHAR NOT NULL,
    cursor_date DATE,
    cursor_timestamp_utc TIMESTAMPTZ,
    last_success_utc TIMESTAMPTZ,
    last_error VARCHAR,
    records_total INTEGER NOT NULL,
    PRIMARY KEY (provider, entity_id, dataset)
);

CREATE TABLE IF NOT EXISTS corporate_data_quality_events (
    event_id VARCHAR PRIMARY KEY,
    entity_id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    message VARCHAR NOT NULL,
    details_json VARCHAR NOT NULL,
    created_at_utc TIMESTAMPTZ NOT NULL
);
"""


def _lock_for(path: Path) -> threading.RLock:
    return get_path_lock(path)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_corporate_db_path(db_path: Path | str | None = None) -> Path:
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    env_override = os.environ.get("QUANTOUR_CORPORATE_DB_PATH")
    if env_override:
        return Path(env_override).expanduser().resolve()
    return default_corporate_db_path()


class CorporateStore:
    """Thread-safe DuckDB persistence for Quantour Corporate Intelligence."""

    def __init__(self, db_path: Path | str | None = None, *, read_only: bool = False) -> None:
        self.db_path = resolve_corporate_db_path(db_path)
        self.read_only = read_only

    def exists(self) -> bool:
        return self.db_path.is_file() and self.db_path.stat().st_size > 0

    @contextmanager
    def _connect(self, *, write: bool) -> Iterator[duckdb.DuckDBPyConnection]:
        if write and self.read_only:
            raise PermissionError("CorporateStore opened read_only=True; write operations are disabled.")
        with duckdb_connection(self.db_path, read_only=not write, retries=6) as conn:
            if write:
                conn.execute("SET TimeZone='UTC'")
            yield conn

    def initialize(self, registry: CorporateRegistry | None = None) -> None:
        reg = registry or get_corporate_registry()
        now = datetime.now(timezone.utc)
        with self._connect(write=True) as conn:
            conn.execute(_SCHEMA_SQL)
            for ent in reg.entities():
                conn.execute(
                    """
                    INSERT INTO corporate_entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (entity_id) DO UPDATE SET
                        company_id = excluded.company_id,
                        fundamental_company_id = excluded.fundamental_company_id,
                        legal_name = excluded.legal_name,
                        display_name = excluded.display_name,
                        entity_kind = excluded.entity_kind,
                        nse_symbol = excluded.nse_symbol,
                        bse_code = excluded.bse_code,
                        isin = excluded.isin,
                        historical_isins_json = excluded.historical_isins_json,
                        cin = excluded.cin,
                        sec_cik = excluded.sec_cik,
                        industry = excluded.industry,
                        subindustry = excluded.subindustry,
                        official_website = excluded.official_website,
                        ir_website = excluded.ir_website,
                        financial_year_end = excluded.financial_year_end,
                        reporting_currency = excluded.reporting_currency,
                        accounting_standard = excluded.accounting_standard,
                        available_scopes_json = excluded.available_scopes_json,
                        listing_status = excluded.listing_status,
                        instrument_id = excluded.instrument_id,
                        market_symbol = excluded.market_symbol,
                        source_attribution = excluded.source_attribution,
                        updated_at_utc = excluded.updated_at_utc
                    """,
                    [
                        ent.entity_id, ent.company_id, ent.fundamental_company_id, ent.legal_name, ent.display_name,
                        ent.entity_kind, ent.nse_symbol, ent.bse_code, ent.isin, json.dumps(ent.historical_isins),
                        ent.cin, ent.sec_cik, ent.industry, ent.subindustry, ent.official_website, ent.ir_website,
                        ent.financial_year_end, ent.reporting_currency, ent.accounting_standard,
                        json.dumps(ent.available_scopes), ent.listing_status, ent.instrument_id, ent.market_symbol,
                        ent.source_attribution, now,
                    ],
                )
            for rel in reg.all_relationships:
                conn.execute(
                    """
                    INSERT INTO entity_relationships VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (relationship_id) DO UPDATE SET
                        ownership_note = excluded.ownership_note,
                        effective_to = excluded.effective_to,
                        source_attribution = excluded.source_attribution,
                        is_active = excluded.is_active
                    """,
                    [
                        rel.relationship_id, rel.source_entity_id, rel.target_entity_id, rel.relationship_type,
                        rel.ownership_note, rel.effective_from, rel.effective_to, rel.source_attribution, rel.is_active,
                    ],
                )
            for rev in reg.all_identity_revisions:
                conn.execute(
                    """
                    INSERT INTO entity_identity_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (revision_id) DO UPDATE SET
                        new_value = excluded.new_value,
                        effective_date = excluded.effective_date
                    """,
                    [rev.revision_id, rev.entity_id, rev.field_name, rev.old_value, rev.new_value, rev.effective_date, rev.source_attribution, now],
                )

    def upsert_announcements(self, records: list[CorporateAnnouncementRecord]) -> int:
        if not records:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO corporate_announcements VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT (announcement_id) DO UPDATE SET
                    canonical_event_id = COALESCE(excluded.canonical_event_id, corporate_announcements.canonical_event_id),
                    last_updated_at_utc = excluded.last_updated_at_utc,
                    attachments_json = excluded.attachments_json,
                    document_hashes_json = excluded.document_hashes_json,
                    attachment_count = excluded.attachment_count,
                    revision_status = excluded.revision_status,
                    related_announcement_ids_json = excluded.related_announcement_ids_json,
                    processing_status = CASE
                        WHEN corporate_announcements.processing_status = 'indexed' THEN 'indexed'
                        ELSE excluded.processing_status
                    END
                """,
                [
                    [
                        r.announcement_id, r.entity_id, r.company_id, r.instrument_id, r.provider, r.exchange,
                        r.original_source_id, r.original_title, r.normalized_title, r.original_category,
                        r.normalized_category, json.dumps(r.multi_label_categories), r.classification_status,
                        r.classification_rule_version, _utc(r.publication_timestamp_utc), r.publication_timestamp_exchange,
                        r.source_timezone, r.event_date, _utc(r.first_discovered_at_utc), _utc(r.acquired_at_utc),
                        _utc(r.last_updated_at_utc), r.original_description, r.source_url, r.attachment_count,
                        json.dumps([a.model_dump() for a in r.attachments]), json.dumps(r.document_hashes),
                        r.language, r.reporting_period, r.reporting_scope, r.materiality, r.revision_status,
                        json.dumps(r.related_announcement_ids), r.canonical_event_id, r.processing_status,
                        r.acquisition_status, r.validation_status, json.dumps(r.raw_payload, default=str),
                    ]
                    for r in records
                ],
            )
        return len(records)

    def upsert_events(self, events: list[CorporateEventRecord], links: list[CorporateEventSourceLink]) -> int:
        if not events:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO corporate_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (event_id) DO UPDATE SET
                    categories_json = excluded.categories_json,
                    source_count = excluded.source_count,
                    providers_json = excluded.providers_json,
                    canonical_title = excluded.canonical_title,
                    reconciliation_confidence = excluded.reconciliation_confidence,
                    review_status = excluded.review_status,
                    dedup_match_reason = excluded.dedup_match_reason,
                    event_group_id = COALESCE(excluded.event_group_id, corporate_events.event_group_id),
                    reporting_period = COALESCE(excluded.reporting_period, corporate_events.reporting_period),
                    reporting_scope = COALESCE(excluded.reporting_scope, corporate_events.reporting_scope),
                    attachment_count = excluded.attachment_count
                """,
                [
                    [
                        e.event_id, e.entity_id, e.company_id, e.instrument_id, e.event_type, e.primary_category,
                        json.dumps(e.categories), e.materiality, e.canonical_title, _utc(e.publication_timestamp_utc),
                        e.publication_timestamp_exchange, e.event_date, e.reporting_period, e.reporting_scope,
                        e.reconciliation_confidence, e.review_status, e.source_count, json.dumps(e.providers),
                        e.dedup_match_reason, e.event_group_id, e.primary_source_url, e.attachment_count,
                    ]
                    for e in events
                ],
            )
            if links:
                conn.executemany(
                    """
                    INSERT INTO corporate_event_sources VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (event_id, announcement_id) DO UPDATE SET
                        match_kind = excluded.match_kind,
                        confidence = excluded.confidence,
                        notes = excluded.notes
                    """,
                    [[lnk.event_id, lnk.announcement_id, lnk.provider, lnk.match_kind, lnk.confidence, lnk.notes] for lnk in links],
                )
        return len(events)

    def replace_entity_events(
        self,
        entity_id: str,
        events: list[CorporateEventRecord],
        links: list[CorporateEventSourceLink],
    ) -> int:
        """Atomically replace canonical events and links for one entity after full reconciliation."""
        with self._connect(write=True) as conn:
            conn.execute("DELETE FROM corporate_event_sources WHERE event_id IN (SELECT event_id FROM corporate_events WHERE entity_id = ?)", [entity_id])
            conn.execute("DELETE FROM corporate_events WHERE entity_id = ?", [entity_id])
        return self.upsert_events(events, links)

    def replace_entity_actions(self, entity_id: str, actions: list[CorporateActionRecord]) -> int:
        """Replace reconciled actions for an entity so duplicate cross-check rows are not retained."""
        with self._connect(write=True) as conn:
            conn.execute("DELETE FROM corporate_actions WHERE entity_id = ?", [entity_id])
        return self.upsert_actions(actions)

    def get_cursor(self, provider: str, entity_id: str, dataset: str = "announcements") -> date | None:
        if not self.exists():
            return None
        with self._connect(write=False) as conn:
            row = conn.execute(
                "SELECT cursor_date FROM disclosure_acquisition_cursors WHERE provider = ? AND entity_id = ? AND dataset = ?",
                [provider, entity_id, dataset],
            ).fetchone()
        return row[0] if row else None

    def record_quality_event(
        self,
        *,
        event_id: str,
        entity_id: str,
        provider: str,
        severity: str,
        category: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO corporate_data_quality_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (event_id) DO UPDATE SET
                    severity = excluded.severity,
                    message = excluded.message,
                    details_json = excluded.details_json,
                    created_at_utc = excluded.created_at_utc
                """,
                [event_id, entity_id, provider, severity, category, message, json.dumps(details or {}, default=str), now],
            )

    def query_quality_events(self, *, entity_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if not self.exists():
            return []
        where = "WHERE entity_id = ?" if entity_id else ""
        params = [entity_id] if entity_id else []
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"SELECT event_id, entity_id, provider, severity, category, message, details_json, created_at_utc FROM corporate_data_quality_events {where} ORDER BY created_at_utc DESC LIMIT ?",
                [*params, max(1, min(limit, 200))],
            ).fetchall()
        return [
            {
                "event_id": r[0], "entity_id": r[1], "provider": r[2], "severity": r[3],
                "category": r[4], "message": r[5], "details": json.loads(r[6] or "{}"),
                "created_at_utc": _utc(r[7]).isoformat() if r[7] else None,
            }
            for r in rows
        ]

    def upsert_actions(self, actions: list[CorporateActionRecord]) -> int:
        if not actions:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO corporate_actions VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT (action_id) DO UPDATE SET
                    ex_date = COALESCE(excluded.ex_date, corporate_actions.ex_date),
                    record_date = COALESCE(excluded.record_date, corporate_actions.record_date),
                    payment_date = COALESCE(excluded.payment_date, corporate_actions.payment_date),
                    dividend_amount = COALESCE(excluded.dividend_amount, corporate_actions.dividend_amount),
                    source_references_json = excluded.source_references_json,
                    confirmation_status = excluded.confirmation_status,
                    revision_status = excluded.revision_status,
                    validation_status = excluded.validation_status,
                    validation_notes_json = excluded.validation_notes_json
                """,
                [
                    [
                        a.action_id, a.entity_id, a.company_id, a.instrument_id, a.action_type, a.original_description,
                        a.announcement_date, a.ex_date, a.record_date, a.effective_date, a.payment_date,
                        a.dividend_amount, a.dividend_currency, a.face_value, a.split_numerator, a.split_denominator,
                        a.bonus_ratio, a.rights_ratio, a.rights_subscription_price, a.buyback_price, a.buyback_method,
                        json.dumps(a.source_references), a.primary_provider, a.confirmation_status,
                        a.revision_status, a.validation_status, json.dumps(a.validation_notes),
                    ]
                    for a in actions
                ],
            )
        return len(actions)

    def upsert_calendar(self, items: list[EarningsCalendarEventRecord]) -> int:
        if not items:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO earnings_calendar VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (calendar_event_id) DO UPDATE SET
                    scheduled_date = excluded.scheduled_date,
                    scheduled_time = COALESCE(excluded.scheduled_time, earnings_calendar.scheduled_time),
                    confirmation_status = excluded.confirmation_status,
                    actual_occurrence_utc = COALESCE(excluded.actual_occurrence_utc, earnings_calendar.actual_occurrence_utc),
                    associated_document_ids_json = excluded.associated_document_ids_json,
                    cancellation_status = excluded.cancellation_status,
                    rescheduling_history_json = excluded.rescheduling_history_json
                """,
                [
                    [
                        c.calendar_event_id, c.entity_id, c.company_id, c.event_type, c.title, c.scheduled_date,
                        c.scheduled_time, c.timezone_name, c.reporting_period, c.confirmation_status,
                        c.announcement_source, c.source_url, c.methodology_note, _utc(c.actual_occurrence_utc),
                        json.dumps(c.associated_document_ids), c.cancellation_status, json.dumps(c.rescheduling_history),
                    ]
                    for c in items
                ],
            )
        return len(items)

    def upsert_earnings_releases(self, releases: list[EarningsReleaseRecord]) -> int:
        if not releases:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO earnings_releases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (release_id) DO UPDATE SET
                    associated_announcement_ids_json = excluded.associated_announcement_ids_json,
                    associated_document_ids_json = excluded.associated_document_ids_json,
                    extraction_status = excluded.extraction_status,
                    ingestion_status = excluded.ingestion_status,
                    rag_indexing_status = excluded.rag_indexing_status,
                    source_provenance_json = excluded.source_provenance_json,
                    revision_status = excluded.revision_status,
                    prior_release_id = COALESCE(excluded.prior_release_id, earnings_releases.prior_release_id)
                """,
                [
                    [
                        r.release_id, r.entity_id, r.company_id, r.financial_year, r.fiscal_quarter, r.calendar_period,
                        r.period_start, r.period_end, r.announcement_date, _utc(r.publication_timestamp_utc),
                        r.reporting_scope, r.audit_status, r.accounting_standard,
                        json.dumps(r.associated_announcement_ids), json.dumps(r.associated_document_ids),
                        r.extraction_status, r.ingestion_status, r.rag_indexing_status,
                        json.dumps(r.source_provenance), r.revision_status, r.prior_release_id,
                    ]
                    for r in releases
                ],
            )
        return len(releases)

    def upsert_documents(self, docs: list[CorporateDocumentRecord]) -> int:
        if not docs:
            return 0
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO source_documents VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT (document_id) DO UPDATE SET
                    local_path = COALESCE(excluded.local_path, source_documents.local_path),
                    sha256 = COALESCE(excluded.sha256, source_documents.sha256),
                    file_size_bytes = COALESCE(excluded.file_size_bytes, source_documents.file_size_bytes),
                    page_count = COALESCE(excluded.page_count, source_documents.page_count),
                    has_page_numbers = excluded.has_page_numbers,
                    lifecycle_status = CASE
                        WHEN excluded.lifecycle_status = 'discovered'
                             AND source_documents.lifecycle_status IN (
                                 'registered', 'downloaded', 'extracted', 'chunked', 'indexed',
                                 'superseded', 'duplicate', 'skipped', 'quarantined'
                             )
                        THEN source_documents.lifecycle_status
                        ELSE excluded.lifecycle_status
                    END,
                    chunk_count = CASE WHEN excluded.chunk_count > 0 THEN excluded.chunk_count ELSE source_documents.chunk_count END,
                    supersedes_document_id = CASE
                        WHEN excluded.lifecycle_status = 'discovered'
                        THEN COALESCE(excluded.supersedes_document_id, source_documents.supersedes_document_id)
                        ELSE excluded.supersedes_document_id
                    END,
                    error_message = CASE
                        WHEN excluded.lifecycle_status = 'discovered'
                             AND source_documents.lifecycle_status IN (
                                 'registered', 'downloaded', 'extracted', 'chunked', 'indexed',
                                 'superseded', 'duplicate', 'skipped', 'quarantined'
                             )
                        THEN source_documents.error_message
                        ELSE excluded.error_message
                    END,
                    acquired_at_utc = COALESCE(excluded.acquired_at_utc, source_documents.acquired_at_utc),
                    processed_at_utc = COALESCE(excluded.processed_at_utc, source_documents.processed_at_utc)
                """,
                [
                    [
                        d.document_id, d.entity_id, d.company_id, d.provider, d.document_type, d.file_format,
                        d.title, d.source_url, d.local_path, d.sha256, d.file_size_bytes, d.page_count,
                        d.has_page_numbers, d.publication_date, d.reporting_period, d.reporting_scope,
                        d.corporate_event_id, d.announcement_id, d.lifecycle_status, d.chunk_count,
                        d.supersedes_document_id, d.error_message, _utc(d.acquired_at_utc), _utc(d.processed_at_utc),
                    ]
                    for d in docs
                ],
            )
        return len(docs)

    def update_cursor(
        self,
        provider: str,
        entity_id: str,
        dataset: str,
        *,
        cursor_date: date | None,
        records_total: int,
        last_error: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO disclosure_acquisition_cursors VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, entity_id, dataset) DO UPDATE SET
                    cursor_date = COALESCE(excluded.cursor_date, disclosure_acquisition_cursors.cursor_date),
                    cursor_timestamp_utc = excluded.cursor_timestamp_utc,
                    last_success_utc = CASE WHEN excluded.last_error IS NULL THEN excluded.last_success_utc ELSE disclosure_acquisition_cursors.last_success_utc END,
                    last_error = excluded.last_error,
                    records_total = GREATEST(disclosure_acquisition_cursors.records_total, excluded.records_total)
                """,
                [provider, entity_id, dataset, cursor_date, now, now if last_error is None else None, last_error, records_total],
            )

    def record_run(
        self,
        *,
        run_id: str,
        operation: str,
        provider: str,
        entity_id: str | None,
        status: str,
        announcements_discovered: int,
        events_reconciled: int,
        actions_upserted: int,
        documents_registered: int,
        started_at_utc: datetime,
        error_message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO disclosure_acquisition_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET
                    status = excluded.status,
                    announcements_discovered = excluded.announcements_discovered,
                    events_reconciled = excluded.events_reconciled,
                    actions_upserted = excluded.actions_upserted,
                    documents_registered = excluded.documents_registered,
                    finished_at_utc = excluded.finished_at_utc,
                    error_message = excluded.error_message,
                    details_json = excluded.details_json
                """,
                [
                    run_id, operation, provider, entity_id, status, announcements_discovered, events_reconciled,
                    actions_upserted, documents_registered, _utc(started_at_utc), now, error_message,
                    json.dumps(details or {}, default=str),
                ],
            )

    def load_all_announcements(self, entity_id: str | None = None) -> list[CorporateAnnouncementRecord]:
        if not self.exists():
            return []
        where = "WHERE entity_id = ?" if entity_id else ""
        params = [entity_id] if entity_id else []
        with self._connect(write=False) as conn:
            rows = conn.execute(f"SELECT * FROM corporate_announcements {where} ORDER BY publication_timestamp_utc DESC", params).fetchall()
        return [self._row_to_announcement(r) for r in rows]

    @staticmethod
    def _row_to_announcement(r: tuple[Any, ...]) -> CorporateAnnouncementRecord:
        atts = [AttachmentRef.model_validate(a) for a in json.loads(r[24] or "[]")]
        return CorporateAnnouncementRecord(
            announcement_id=r[0],
            entity_id=r[1],
            company_id=r[2],
            instrument_id=r[3],
            provider=r[4],
            exchange=r[5],
            original_source_id=r[6],
            original_title=r[7],
            normalized_title=r[8],
            original_category=r[9],
            normalized_category=r[10],
            multi_label_categories=json.loads(r[11] or "[]"),
            classification_status=r[12],
            classification_rule_version=r[13],
            publication_timestamp_utc=_utc(r[14]) or datetime.now(timezone.utc),
            publication_timestamp_exchange=r[15],
            source_timezone=r[16],
            event_date=r[17],
            first_discovered_at_utc=_utc(r[18]) or datetime.now(timezone.utc),
            acquired_at_utc=_utc(r[19]) or datetime.now(timezone.utc),
            last_updated_at_utc=_utc(r[20]) or datetime.now(timezone.utc),
            original_description=r[21],
            source_url=r[22],
            attachment_count=int(r[23] or 0),
            attachments=atts,
            document_hashes=json.loads(r[25] or "[]"),
            language=r[26],
            reporting_period=r[27],
            reporting_scope=r[28],
            materiality=r[29],
            revision_status=r[30],
            related_announcement_ids=json.loads(r[31] or "[]"),
            canonical_event_id=r[32],
            processing_status=r[33],
            acquisition_status=r[34],
            validation_status=r[35],
            raw_payload=json.loads(r[36] or "{}"),
        )

    def query_announcements(
        self,
        *,
        entity_id: str | None = None,
        industry: str | None = None,
        category: str | None = None,
        provider: str | None = None,
        materiality: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CorporateAnnouncementRecord], int]:
        if not self.exists():
            return [], 0
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(a.entity_id = ? OR a.company_id = ?)")
            params.extend([entity_id, entity_id])
        if industry:
            clauses.append("e.industry = ?")
            params.append(industry)
        if category:
            clauses.append("(a.normalized_category = ? OR a.multi_label_categories_json LIKE ?)")
            params.extend([category, f'%"{category}"%'])
        if provider:
            clauses.append("a.provider = ?")
            params.append(provider)
        if materiality:
            clauses.append("a.materiality = ?")
            params.append(materiality)
        if start_date:
            clauses.append("CAST(a.publication_timestamp_utc AS DATE) >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("CAST(a.publication_timestamp_utc AS DATE) <= ?")
            params.append(end_date)
        if search:
            clauses.append("(LOWER(a.original_title) LIKE ? OR LOWER(COALESCE(a.original_description, '')) LIKE ?)")
            q = f"%{search.strip().lower()}%"
            params.extend([q, q])
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 500))
        bounded_offset = max(0, offset)
        with self._connect(write=False) as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM corporate_announcements a LEFT JOIN corporate_entities e ON a.entity_id = e.entity_id WHERE {where_sql}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT a.* FROM corporate_announcements a
                LEFT JOIN corporate_entities e ON a.entity_id = e.entity_id
                WHERE {where_sql}
                ORDER BY a.publication_timestamp_utc DESC, a.announcement_id ASC
                LIMIT ? OFFSET ?
                """,
                [*params, bounded_limit, bounded_offset],
            ).fetchall()
        return [self._row_to_announcement(r) for r in rows], int(total)

    def query_events(
        self,
        *,
        entity_id: str | None = None,
        industry: str | None = None,
        category: str | None = None,
        provider: str | None = None,
        materiality: str | None = None,
        reporting_period: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CorporateEventRecord], int]:
        if not self.exists():
            return [], 0
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(ev.entity_id = ? OR ev.company_id = ?)")
            params.extend([entity_id, entity_id])
        if industry:
            clauses.append("e.industry = ?")
            params.append(industry)
        if category:
            clauses.append("(ev.primary_category = ? OR ev.categories_json LIKE ?)")
            params.extend([category, f'%"{category}"%'])
        if provider:
            clauses.append("ev.providers_json LIKE ?")
            params.append(f'%"{provider}"%')
        if materiality:
            clauses.append("ev.materiality = ?")
            params.append(materiality)
        if reporting_period:
            clauses.append("ev.reporting_period = ?")
            params.append(reporting_period)
        if start_date:
            clauses.append("CAST(ev.publication_timestamp_utc AS DATE) >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("CAST(ev.publication_timestamp_utc AS DATE) <= ?")
            params.append(end_date)
        if search:
            clauses.append("LOWER(ev.canonical_title) LIKE ?")
            params.append(f"%{search.strip().lower()}%")
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 500))
        bounded_offset = max(0, offset)
        with self._connect(write=False) as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM corporate_events ev LEFT JOIN corporate_entities e ON ev.entity_id = e.entity_id WHERE {where_sql}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT ev.* FROM corporate_events ev
                LEFT JOIN corporate_entities e ON ev.entity_id = e.entity_id
                WHERE {where_sql}
                ORDER BY ev.publication_timestamp_utc DESC, ev.event_id ASC
                LIMIT ? OFFSET ?
                """,
                [*params, bounded_limit, bounded_offset],
            ).fetchall()
        events = [
            CorporateEventRecord(
                event_id=r[0], entity_id=r[1], company_id=r[2], instrument_id=r[3], event_type=r[4],
                primary_category=r[5], categories=json.loads(r[6] or "[]"), materiality=r[7],
                canonical_title=r[8], publication_timestamp_utc=_utc(r[9]) or datetime.now(timezone.utc),
                publication_timestamp_exchange=r[10], event_date=r[11], reporting_period=r[12],
                reporting_scope=r[13], reconciliation_confidence=float(r[14]), review_status=r[15],
                source_count=int(r[16]), providers=json.loads(r[17] or "[]"), dedup_match_reason=r[18],
                event_group_id=r[19], primary_source_url=r[20], attachment_count=int(r[21] or 0),
            )
            for r in rows
        ]
        return events, int(total)

    def get_event_details(self, event_id: str) -> dict[str, Any] | None:
        if not self.exists():
            return None
        with self._connect(write=False) as conn:
            ev_row = conn.execute("SELECT * FROM corporate_events WHERE event_id = ?", [event_id]).fetchone()
            if ev_row is None:
                return None
            ann_rows = conn.execute(
                """
                SELECT a.* FROM corporate_announcements a
                JOIN corporate_event_sources l ON a.announcement_id = l.announcement_id
                WHERE l.event_id = ?
                ORDER BY a.publication_timestamp_utc DESC
                """,
                [event_id],
            ).fetchall()
            doc_rows = conn.execute(
                "SELECT * FROM source_documents WHERE corporate_event_id = ? OR announcement_id IN (SELECT announcement_id FROM corporate_event_sources WHERE event_id = ?)",
                [event_id, event_id],
            ).fetchall()
        ev = CorporateEventRecord(
            event_id=ev_row[0], entity_id=ev_row[1], company_id=ev_row[2], instrument_id=ev_row[3],
            event_type=ev_row[4], primary_category=ev_row[5], categories=json.loads(ev_row[6] or "[]"),
            materiality=ev_row[7], canonical_title=ev_row[8],
            publication_timestamp_utc=_utc(ev_row[9]) or datetime.now(timezone.utc),
            publication_timestamp_exchange=ev_row[10], event_date=ev_row[11], reporting_period=ev_row[12],
            reporting_scope=ev_row[13], reconciliation_confidence=float(ev_row[14]), review_status=ev_row[15],
            source_count=int(ev_row[16]), providers=json.loads(ev_row[17] or "[]"), dedup_match_reason=ev_row[18],
            event_group_id=ev_row[19], primary_source_url=ev_row[20], attachment_count=int(ev_row[21] or 0),
        )
        return {
            "event": ev,
            "sources": [self._row_to_announcement(r) for r in ann_rows],
            "documents": [self._row_to_document(r) for r in doc_rows],
        }

    def query_actions(
        self,
        *,
        entity_id: str | None = None,
        action_type: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        upcoming_only: bool = False,
        limit: int = 100,
    ) -> list[CorporateActionRecord]:
        if not self.exists():
            return []
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(entity_id = ? OR company_id = ?)")
            params.extend([entity_id, entity_id])
        if action_type:
            clauses.append("action_type = ?")
            params.append(action_type)
        if start_date:
            clauses.append("COALESCE(ex_date, record_date, announcement_date) >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("COALESCE(ex_date, record_date, announcement_date) <= ?")
            params.append(end_date)
        if upcoming_only:
            clauses.append("COALESCE(ex_date, record_date, effective_date, payment_date) >= CURRENT_DATE")
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 500))
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM corporate_actions
                WHERE {where_sql}
                ORDER BY COALESCE(ex_date, record_date, effective_date, announcement_date) DESC NULLS LAST, action_id ASC
                LIMIT ?
                """,
                [*params, bounded_limit],
            ).fetchall()
        return [
            CorporateActionRecord(
                action_id=r[0], entity_id=r[1], company_id=r[2], instrument_id=r[3], action_type=r[4],
                original_description=r[5], announcement_date=r[6], ex_date=r[7], record_date=r[8],
                effective_date=r[9], payment_date=r[10], dividend_amount=r[11], dividend_currency=r[12],
                face_value=r[13], split_numerator=r[14], split_denominator=r[15], bonus_ratio=r[16],
                rights_ratio=r[17], rights_subscription_price=r[18], buyback_price=r[19], buyback_method=r[20],
                source_references=json.loads(r[21] or "[]"), primary_provider=r[22],
                confirmation_status=r[23], revision_status=r[24], validation_status=r[25],
                validation_notes=json.loads(r[26] or "[]"),
            )
            for r in rows
        ]

    def query_calendar(
        self,
        *,
        entity_id: str | None = None,
        confirmation_status: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
    ) -> list[EarningsCalendarEventRecord]:
        if not self.exists():
            return []
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(entity_id = ? OR company_id = ?)")
            params.extend([entity_id, entity_id])
        if confirmation_status:
            clauses.append("confirmation_status = ?")
            params.append(confirmation_status)
        if start_date:
            clauses.append("scheduled_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("scheduled_date <= ?")
            params.append(end_date)
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 500))
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"SELECT * FROM earnings_calendar WHERE {where_sql} ORDER BY scheduled_date DESC, calendar_event_id ASC LIMIT ?",
                [*params, bounded_limit],
            ).fetchall()
        return [
            EarningsCalendarEventRecord(
                calendar_event_id=r[0], entity_id=r[1], company_id=r[2], event_type=r[3], title=r[4],
                scheduled_date=r[5], scheduled_time=r[6], timezone_name=r[7], reporting_period=r[8],
                confirmation_status=r[9], announcement_source=r[10], source_url=r[11], methodology_note=r[12],
                actual_occurrence_utc=_utc(r[13]), associated_document_ids=json.loads(r[14] or "[]"),
                cancellation_status=r[15], rescheduling_history=json.loads(r[16] or "[]"),
            )
            for r in rows
        ]

    def query_earnings_releases(
        self,
        *,
        entity_id: str | None = None,
        reporting_period: str | None = None,
        reporting_scope: str | None = None,
        only_pending: bool = False,
        limit: int = 50,
    ) -> list[EarningsReleaseRecord]:
        if not self.exists():
            return []
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(entity_id = ? OR company_id = ?)")
            params.extend([entity_id, entity_id])
        if reporting_period:
            clauses.append("calendar_period = ?")
            params.append(reporting_period)
        if reporting_scope:
            clauses.append("reporting_scope = ?")
            params.append(reporting_scope)
        order_by = ["COALESCE(announcement_date, period_end) DESC NULLS LAST", "calendar_period DESC", "release_id ASC"]
        if only_pending:
            pending = "(ingestion_status = 'pending' OR extraction_status = 'discovered')"
            clauses.append(f"({pending} OR ingestion_status IN ('awaiting_download', 'download_failed'))")
            order_by.insert(0, f"CASE WHEN {pending} THEN 0 ELSE 1 END")
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 200))
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM earnings_releases
                WHERE {where_sql}
                ORDER BY {', '.join(order_by)}
                LIMIT ?
                """,
                [*params, bounded_limit],
            ).fetchall()
        return [
            EarningsReleaseRecord(
                release_id=r[0], entity_id=r[1], company_id=r[2], financial_year=r[3], fiscal_quarter=r[4],
                calendar_period=r[5], period_start=r[6], period_end=r[7], announcement_date=r[8],
                publication_timestamp_utc=_utc(r[9]), reporting_scope=r[10], audit_status=r[11],
                accounting_standard=r[12], associated_announcement_ids=json.loads(r[13] or "[]"),
                associated_document_ids=json.loads(r[14] or "[]"), extraction_status=r[15],
                ingestion_status=r[16], rag_indexing_status=r[17],
                source_provenance=json.loads(r[18] or "[]"), revision_status=r[19], prior_release_id=r[20],
            )
            for r in rows
        ]

    def query_documents(
        self,
        *,
        entity_id: str | None = None,
        lifecycle_status: str | None = None,
        lifecycle_statuses: list[str] | None = None,
        exclude_statuses: list[str] | None = None,
        provider: str | None = None,
        reporting_period: str | None = None,
        document_type: str | None = None,
        document_types: list[str] | None = None,
        priority_order: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[CorporateDocumentRecord]:
        if not self.exists():
            return []
        clauses = ["1=1"]
        params: list[Any] = []
        if entity_id:
            clauses.append("(entity_id = ? OR company_id = ?)")
            params.extend([entity_id, entity_id])
        if lifecycle_status:
            clauses.append("lifecycle_status = ?")
            params.append(lifecycle_status)
        if lifecycle_statuses:
            phs = ", ".join(["?"] * len(lifecycle_statuses))
            clauses.append(f"lifecycle_status IN ({phs})")
            params.extend(lifecycle_statuses)
        if exclude_statuses:
            phs = ", ".join(["?"] * len(exclude_statuses))
            clauses.append(f"lifecycle_status NOT IN ({phs})")
            params.extend(exclude_statuses)
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        if reporting_period:
            clauses.append("reporting_period = ?")
            params.append(reporting_period)
        if document_type:
            clauses.append("document_type = ?")
            params.append(document_type)
        if document_types:
            phs = ", ".join(["?"] * len(document_types))
            clauses.append(f"document_type IN ({phs})")
            params.extend(document_types)
        where_sql = " AND ".join(clauses)
        bounded_limit = max(1, min(limit, 5000))
        bounded_offset = max(0, offset)
        order_sql = "COALESCE(publication_date, CAST(acquired_at_utc AS DATE)) DESC NULLS LAST, document_id ASC"
        if priority_order:
            order_sql = """
                CASE WHEN local_path IS NOT NULL AND local_path != '' THEN 0 ELSE 1 END ASC,
                CASE document_type
                    WHEN 'financial_results' THEN 0
                    WHEN 'earnings_release' THEN 1
                    WHEN 'investor_presentation' THEN 2
                    WHEN 'annual_report' THEN 3
                    WHEN 'material_disclosure' THEN 4
                    WHEN 'earnings_call' THEN 5
                    WHEN 'acquisition' THEN 6
                    WHEN 'credit_rating' THEN 7
                    WHEN 'financing' THEN 8
                    WHEN 'dividend' THEN 9
                    WHEN 'governance' THEN 10
                    ELSE 90
                END ASC,
                CASE LOWER(file_format)
                    WHEN 'xbrl' THEN 0
                    WHEN 'xml' THEN 0
                    WHEN 'pdf' THEN 1
                    WHEN 'html' THEN 2
                    ELSE 3
                END ASC,
                COALESCE(publication_date, CAST(acquired_at_utc AS DATE)) DESC NULLS LAST,
                document_id ASC
            """
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"SELECT * FROM source_documents WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, bounded_limit, bounded_offset],
            ).fetchall()
        return [self._row_to_document(r) for r in rows]

    @staticmethod
    def _row_to_document(r: tuple[Any, ...]) -> CorporateDocumentRecord:
        return CorporateDocumentRecord(
            document_id=r[0], entity_id=r[1], company_id=r[2], provider=r[3], document_type=r[4],
            file_format=r[5], title=r[6], source_url=r[7], local_path=r[8], sha256=r[9],
            file_size_bytes=r[10], page_count=r[11], has_page_numbers=bool(r[12]),
            publication_date=r[13], reporting_period=r[14], reporting_scope=r[15],
            corporate_event_id=r[16], announcement_id=r[17], lifecycle_status=r[18],
            chunk_count=int(r[19] or 0), supersedes_document_id=r[20], error_message=r[21],
            acquired_at_utc=_utc(r[22]), processed_at_utc=_utc(r[23]),
        )

    def coverage_summary(self) -> dict[str, Any]:
        if not self.exists():
            return {
                "storage_ready": False,
                "counts": {
                    "entities": 0, "announcements": 0, "events": 0, "duplicates_reconciled": 0,
                    "earnings_releases": 0, "calendar_events": 0, "corporate_actions": 0,
                    "documents_total": 0, "documents_indexed": 0,
                },
                "by_entity": [],
                "by_provider": [],
                "recent_runs": [],
            }
        with self._connect(write=False) as conn:
            counts = {
                "entities": int(conn.execute("SELECT COUNT(*) FROM corporate_entities").fetchone()[0]),
                "announcements": int(conn.execute("SELECT COUNT(*) FROM corporate_announcements").fetchone()[0]),
                "events": int(conn.execute("SELECT COUNT(*) FROM corporate_events").fetchone()[0]),
                "duplicates_reconciled": int(conn.execute("SELECT COUNT(*) FROM corporate_event_sources").fetchone()[0]) - int(conn.execute("SELECT COUNT(*) FROM corporate_events").fetchone()[0]),
                "earnings_releases": int(conn.execute("SELECT COUNT(*) FROM earnings_releases").fetchone()[0]),
                "calendar_events": int(conn.execute("SELECT COUNT(*) FROM earnings_calendar").fetchone()[0]),
                "corporate_actions": int(conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0]),
                "documents_total": int(conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0]),
                "documents_indexed": int(conn.execute("SELECT COUNT(*) FROM source_documents WHERE lifecycle_status = 'indexed'").fetchone()[0]),
            }
            doc_status_rows = conn.execute(
                "SELECT lifecycle_status, COUNT(*) FROM source_documents GROUP BY lifecycle_status ORDER BY 2 DESC"
            ).fetchall()
            counts["documents_by_status"] = {str(r[0]): int(r[1]) for r in doc_status_rows}
            counts["duplicates_reconciled"] = max(0, counts["duplicates_reconciled"])
            ent_rows = conn.execute(
                """
                WITH ann_agg AS (
                    SELECT entity_id,
                           COUNT(*) AS ann_cnt,
                           MAX(publication_timestamp_utc) AS latest_pub_utc
                    FROM corporate_announcements
                    GROUP BY entity_id
                ),
                evt_agg AS (
                    SELECT entity_id, COUNT(*) AS evt_cnt
                    FROM corporate_events
                    GROUP BY entity_id
                ),
                act_agg AS (
                    SELECT entity_id, COUNT(*) AS act_cnt
                    FROM corporate_actions
                    GROUP BY entity_id
                ),
                er_agg AS (
                    SELECT entity_id, COUNT(*) AS er_cnt
                    FROM earnings_releases
                    GROUP BY entity_id
                )
                SELECT e.entity_id, e.display_name, e.nse_symbol, e.bse_code, e.isin,
                       COALESCE(a.ann_cnt, 0) AS ann_cnt,
                       COALESCE(ev.evt_cnt, 0) AS evt_cnt,
                       COALESCE(act.act_cnt, 0) AS act_cnt,
                       COALESCE(er.er_cnt, 0) AS er_cnt,
                       a.latest_pub_utc
                FROM corporate_entities e
                LEFT JOIN ann_agg a ON e.entity_id = a.entity_id
                LEFT JOIN evt_agg ev ON e.entity_id = ev.entity_id
                LEFT JOIN act_agg act ON e.entity_id = act.entity_id
                LEFT JOIN er_agg er ON e.entity_id = er.entity_id
                ORDER BY e.entity_id
                """
            ).fetchall()
            prov_rows = conn.execute(
                """
                SELECT provider,
                       COUNT(*) AS total_cursors,
                       MAX(cursor_date) AS latest_cursor_date,
                       MAX(last_success_utc) AS latest_success_utc,
                       SUM(records_total) AS records_total
                FROM disclosure_acquisition_cursors
                GROUP BY provider
                ORDER BY provider
                """
            ).fetchall()
            run_rows = conn.execute(
                "SELECT run_id, operation, provider, entity_id, status, announcements_discovered, events_reconciled, actions_upserted, documents_registered, started_at_utc, finished_at_utc, error_message FROM disclosure_acquisition_runs ORDER BY started_at_utc DESC LIMIT 12"
            ).fetchall()
        return {
            "storage_ready": True,
            "db_path": str(self.db_path),
            "counts": counts,
            "by_entity": [
                {
                    "entity_id": r[0], "display_name": r[1], "nse_symbol": r[2], "bse_code": r[3], "isin": r[4],
                    "announcements": int(r[5]), "events": int(r[6]), "actions": int(r[7]), "earnings_releases": int(r[8]),
                    "latest_publication_utc": _utc(r[9]).isoformat() if r[9] else None,
                }
                for r in ent_rows
            ],
            "by_provider": [
                {
                    "provider": r[0], "tracked_cursors": int(r[1]),
                    "latest_cursor_date": r[2].isoformat() if r[2] else None,
                    "latest_success_utc": _utc(r[3]).isoformat() if r[3] else None,
                    "records_total": int(r[4] or 0),
                }
                for r in prov_rows
            ],
            "recent_runs": [
                {
                    "run_id": r[0], "operation": r[1], "provider": r[2], "entity_id": r[3], "status": r[4],
                    "announcements_discovered": int(r[5]), "events_reconciled": int(r[6]),
                    "actions_upserted": int(r[7]), "documents_registered": int(r[8]),
                    "started_at_utc": _utc(r[9]).isoformat() if r[9] else None,
                    "finished_at_utc": _utc(r[10]).isoformat() if r[10] else None,
                    "error_message": r[11],
                }
                for r in run_rows
            ],
        }
