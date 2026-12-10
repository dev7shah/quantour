"""Incremental staging, versioned normalisation, and core contract validation."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from quantour.core.models import ObservationRecord, PeriodSpec, SourceSpec, ValidationIssue
from quantour.core.normalization import build_observation_id, normalize_value_with_metadata
from quantour.core.validation import partition_observations, validate_observations
from quantour.ingestion.licensing import classify_source_license
from quantour.ingestion.registry import IngestionRegistry, MetricMappingRule, normalize_provider_unit
from quantour.ops.paths import default_staging_ledger_path
from quantour.providers.cache import Acquisition

DEFAULT_LEDGER_PATH = default_staging_ledger_path()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_sha256(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _fact_snapshot(source_key: str, record: dict[str, Any]) -> tuple[str, str]:
    filing = record.get("accession") or record.get("source_id") or record.get("period_end") or "row"
    # A refreshed bundle can contain entirely unchanged individual facts.
    fact = {key: value for key, value in record.items() if key not in {"source_sha256", "catalog_sha256"}}
    return f"{source_key}:{filing}", _stable_sha256(fact)


def _ensure_https_url(url: str | None, provider: str, company_id: str) -> str:
    if url and url.startswith("https://"):
        return url
    if url and url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return f"https://quantour.local/provider/{provider}/{company_id}"


@dataclass(frozen=True)
class StageResult:
    """Outcome summary of staging + normalising a provider acquisition."""

    batch_id: str
    provider: str
    company_id: str
    skipped_unchanged: bool
    unchanged_facts_skipped: int
    staged_snapshot_count: int
    normalised_total: int
    mapped_count: int
    blocked_count: int
    valid_count: int
    quarantined_count: int
    revision_seq: int
    dry_run: bool = False
    preview_rows: tuple[dict[str, Any], ...] = ()


class IngestionLedger:
    """ACID SQLite store for staging snapshots, normalised candidates, and audit trails."""

    def __init__(self, db_path: Path = DEFAULT_LEDGER_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS source_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    accession TEXT,
                    source_url TEXT,
                    publication_date TEXT,
                    content_sha256 TEXT NOT NULL,
                    selection_sha256 TEXT,
                    license_class TEXT NOT NULL,
                    restricted INTEGER NOT NULL,
                    revision_seq INTEGER NOT NULL,
                    prior_snapshot_id TEXT,
                    status TEXT NOT NULL,
                    raw_payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_lookup
                    ON source_snapshots(provider, company_id, source_key, content_sha256);

                CREATE TABLE IF NOT EXISTS staging_batches (
                    batch_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    artifact_sha256 TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    unchanged_skipped INTEGER NOT NULL DEFAULT 0,
                    source_url TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS staged_observations (
                    staged_id TEXT PRIMARY KEY,
                    observation_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    industry_id TEXT NOT NULL,
                    period_id TEXT,
                    fiscal_period_code TEXT,
                    fiscal_year TEXT,
                    period_label TEXT,
                    period_start_date TEXT,
                    period_end_date TEXT,
                    period_duration_days INTEGER,
                    source_period_start TEXT,
                    source_period_end TEXT,
                    source_currency TEXT,
                    metric_id TEXT,
                    metric_classification TEXT,
                    raw_concept TEXT NOT NULL,
                    raw_value TEXT,
                    raw_unit TEXT,
                    raw_numeric REAL,
                    canonical_value REAL,
                    canonical_unit TEXT,
                    transformation_factor REAL,
                    transformation_note TEXT,
                    taxonomy TEXT,
                    accounting_standard TEXT,
                    reporting_scope TEXT NOT NULL,
                    scope_group TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    source_url TEXT,
                    accession TEXT,
                    publication_date TEXT,
                    source_sha256 TEXT NOT NULL,
                    evidence_snippet TEXT NOT NULL,
                    mapping_id TEXT,
                    mapping_version TEXT,
                    extraction_method TEXT NOT NULL,
                    license_class TEXT NOT NULL,
                    restricted INTEGER NOT NULL,
                    deployment_eligible INTEGER NOT NULL,
                    normalisation_status TEXT NOT NULL,
                    block_reason TEXT,
                    validation_status TEXT NOT NULL,
                    validation_notes TEXT,
                    reconciliation_status TEXT NOT NULL,
                    reconciliation_notes TEXT,
                    reconciled_with TEXT,
                    approval_status TEXT NOT NULL,
                    approved_by TEXT,
                    approved_at TEXT,
                    approval_note TEXT,
                    promotion_status TEXT NOT NULL,
                    promoted_at TEXT,
                    supersedes_observation_id TEXT,
                    version_number INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (snapshot_id) REFERENCES source_snapshots(snapshot_id)
                );
                CREATE INDEX IF NOT EXISTS idx_staged_key
                    ON staged_observations(company_id, period_id, metric_id, reporting_scope);
                CREATE INDEX IF NOT EXISTS idx_staged_obs_id
                    ON staged_observations(observation_id);

                CREATE TABLE IF NOT EXISTS staged_validation_issues (
                    issue_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    category TEXT NOT NULL,
                    entity_ref TEXT NOT NULL,
                    message TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS promotion_audit_log (
                    audit_id TEXT PRIMARY KEY,
                    target_db_path TEXT NOT NULL,
                    dry_run INTEGER NOT NULL,
                    pre_dataset_version TEXT,
                    post_dataset_version TEXT,
                    inserted_count INTEGER NOT NULL,
                    updated_restatement_count INTEGER NOT NULL,
                    skipped_identical_count INTEGER NOT NULL,
                    blocked_count INTEGER NOT NULL,
                    operator TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS promotion_intents (
                    audit_id TEXT PRIMARY KEY,
                    target_db_path TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    pre_dataset_version TEXT,
                    post_dataset_version TEXT,
                    insert_staged_ids_json TEXT NOT NULL,
                    restatement_pairs_json TEXT NOT NULL,
                    identical_staged_ids_json TEXT NOT NULL,
                    blocked_count INTEGER NOT NULL,
                    proposed_actions_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    recovery_notes TEXT,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                """
            )
            snapshot_columns = {row[1] for row in conn.execute("PRAGMA table_info(source_snapshots)")}
            if "selection_sha256" not in snapshot_columns:
                conn.execute("ALTER TABLE source_snapshots ADD COLUMN selection_sha256 TEXT")
            observation_columns = {row[1] for row in conn.execute("PRAGMA table_info(staged_observations)")}
            if "source_period_end" not in observation_columns:
                conn.execute("ALTER TABLE staged_observations ADD COLUMN source_period_start TEXT")
                conn.execute("ALTER TABLE staged_observations ADD COLUMN source_period_end TEXT")
                conn.execute("ALTER TABLE staged_observations ADD COLUMN source_currency TEXT")
                conn.execute(
                    """
                    UPDATE staged_observations AS o
                    SET (source_period_start, source_period_end, source_currency) = (
                        SELECT substr(json_extract(s.raw_payload_json, '$.period_start'), 1, 10),
                               substr(json_extract(s.raw_payload_json, '$.period_end'), 1, 10),
                               coalesce(json_extract(s.raw_payload_json, '$.reporting_currency'),
                                        json_extract(s.raw_payload_json, '$.currency'),
                                        CASE WHEN o.raw_unit IN ('USD', 'INR') THEN o.raw_unit END)
                        FROM source_snapshots s WHERE s.snapshot_id = o.snapshot_id
                    )
                    """
                )
                # Older software approved rows without strict taxonomy and context checks.
                # Require fresh normalization while retaining the old observations and their audit data.
                conn.execute(
                    """
                    UPDATE source_snapshots SET status = 'requires_restaging'
                    WHERE snapshot_id IN (
                        SELECT snapshot_id FROM staged_observations WHERE promotion_status = 'unpromoted'
                    )
                    """
                )
                conn.execute(
                    """
                    UPDATE staged_observations SET validation_status = 'stale_mapping',
                        reconciliation_status = 'requires_restaging', approval_status = 'not_eligible'
                    WHERE promotion_status = 'unpromoted'
                    """
                )

    def fetch_observations(
        self,
        *,
        company_id: str | None = None,
        approval_status: str | None = None,
        promotion_status: str | None = None,
        include_blocked: bool = True,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if company_id:
            clauses.append("company_id = ?")
            params.append(company_id.strip().lower())
        if approval_status:
            clauses.append("approval_status = ?")
            params.append(approval_status)
        if promotion_status:
            clauses.append("promotion_status = ?")
            params.append(promotion_status)
        if not include_blocked:
            clauses.append("normalisation_status = 'mapped'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM staged_observations {where} ORDER BY created_at ASC, staged_id ASC"
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def review_counts_by_batch(self) -> dict[str, int]:
        """Count pending reviews by batch, including batches with no decisions left."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT batch_id,
                       COUNT(*) FILTER (WHERE approval_status = 'pending' AND promotion_status = 'unpromoted')
                FROM staged_observations
                GROUP BY batch_id
                """
            ).fetchall()
        return {batch_id: count for batch_id, count in rows}

    def fetch_status_summary(self) -> dict[str, Any]:
        with self.connect() as conn:
            snaps = conn.execute(
                "SELECT provider, company_id, COUNT(*) AS snapshots, MAX(revision_seq) AS max_rev "
                "FROM source_snapshots GROUP BY provider, company_id ORDER BY company_id, provider"
            ).fetchall()
            counts = conn.execute(
                "SELECT normalisation_status, validation_status, reconciliation_status, approval_status, promotion_status, COUNT(*) AS cnt "
                "FROM staged_observations GROUP BY 1,2,3,4,5 ORDER BY cnt DESC"
            ).fetchall()
            promos = conn.execute(
                "SELECT * FROM promotion_audit_log ORDER BY created_at DESC LIMIT 10"
            ).fetchall()
            return {
                "snapshots": [dict(r) for r in snaps],
                "status_breakdown": [dict(r) for r in counts],
                "recent_promotions": [dict(r) for r in promos],
            }


def _resolve_scope(raw_scope: str | None, company_cfg: Any) -> tuple[str, str]:
    cleaned = (raw_scope or "").strip().lower()
    cid = company_cfg.company_id
    if cleaned in {"standalone", "bank_standalone", "banking_standalone"}:
        if company_cfg.industry_id == "telecom":
            if cid == "jio":
                return "jpl_standalone", "jpl_standalone"
            return f"{cid}_standalone", f"{cid}_standalone"
        return f"{cid}_standalone", company_cfg.scope_group
    if cleaned in {"consolidated", f"{cid}_consolidated"}:
        if company_cfg.industry_id == "banking":
            return f"{cid}_consolidated", "banking_consolidated"
        if company_cfg.industry_id == "telecom":
            if cid == "airtel":
                return "consolidated_group", "airtel_consolidated_group"
            if cid == "jio":
                return "digital_services_jpl", "jpl_digital_consolidated"
            if cid == "vi":
                return "consolidated_india", "india_operator_reported"
        return f"{cid}_consolidated", company_cfg.scope_group
    if cleaned in {"filing_entity", ""}:
        return company_cfg.default_reporting_scope, company_cfg.scope_group
    if cleaned == "unknown":
        return "unknown", "unknown"
    return cleaned, (company_cfg.scope_group if cleaned == company_cfg.default_reporting_scope else cleaned)


def _derive_source_meta(
    rec: dict[str, Any],
    acquisition: Acquisition,
    company_id: str,
    default_source_id: str,
) -> tuple[str, str, str, str | None, str | None, str]:
    provider = acquisition.provider.strip().lower()
    accession = rec.get("accession")
    raw_sid = rec.get("source_id")
    filing_url = rec.get("filing_url") or (acquisition.artifacts[0].source_url if acquisition.artifacts else None)
    pub_date = rec.get("revised_at") or rec.get("filed_at")

    if provider == "edgar":
        acc_clean = str(accession or "unknown").replace("-", "_")
        source_id = str(raw_sid or f"{company_id}_edgar_{acc_clean}")
        source_type = "edgar_filing"
        method = "automated_edgar_xbrl"
    elif provider == "nse":
        source_id = str(raw_sid or default_source_id)
        source_type = "nse_xbrl_filing"
        method = "automated_nse_xbrl"
    elif provider == "yahoo":
        source_id = str(raw_sid or f"{company_id}_yahoo_{rec.get('frequency', 'snapshot')}")
        source_type = "yahoo"
        method = "automated_yfinance_api"
    else:
        source_id = str(raw_sid or f"{company_id}_{provider}")
        source_type = rec.get("source_type") or provider
        method = f"automated_{provider}"

    sha = str(
        rec.get("source_sha256")
        or (acquisition.artifacts[0].sha256 if acquisition.artifacts else "")
        or _stable_sha256(rec)
    )
    return source_id, source_type, method, accession, pub_date, sha


def _extract_numeric_value(rec: dict[str, Any], decimals_str: Any = None) -> tuple[float | None, str]:
    raw_val = rec.get("value")
    if raw_val is None:
        return None, ""
    if isinstance(raw_val, (int, float)):
        return float(raw_val), str(raw_val)
    try:
        return float(raw_val), str(raw_val)
    except (TypeError, ValueError):
        return None, str(raw_val)


def _normalise_record(
    rec: dict[str, Any],
    *,
    acquisition: Acquisition,
    registry: IngestionRegistry,
    company_cfg: Any,
    batch_id: str,
    snapshot_id: str,
    license_class: str,
    restricted: bool,
    source_id_fallback: str,
) -> tuple[dict[str, Any], PeriodSpec | None]:
    provider = acquisition.provider.strip().lower()
    concept = str(rec.get("metric") or "").strip()
    taxonomy = rec.get("taxonomy") or ("yfinance" if provider == "yahoo" else "")
    source_id, source_type, extraction_method, accession, pub_date, source_sha = _derive_source_meta(
        rec, acquisition, company_cfg.company_id, source_id_fallback
    )
    source_url = _ensure_https_url(
        rec.get("filing_url") or (acquisition.artifacts[0].source_url if acquisition.artifacts else None),
        provider,
        company_cfg.company_id,
    )
    reporting_scope, scope_group = _resolve_scope(rec.get("scope"), company_cfg)
    raw_numeric, raw_value_str = _extract_numeric_value(rec, rec.get("decimals"))
    raw_unit = normalize_provider_unit(rec.get("unit") or rec.get("reporting_currency"))
    currency = rec.get("reporting_currency") or rec.get("currency")
    if not currency and raw_unit.split("_", 1)[0] in {"USD", "INR"}:
        currency = raw_unit.split("_", 1)[0]
    currency = str(currency).upper() if currency else None

    period_end = rec.get("period_end")
    period_start = rec.get("period_start")
    rec_period_type = str(rec.get("period_type") or "").strip().lower()
    duration_days: int | None = None
    period_id: str | None = None
    period_spec: PeriodSpec | None = None

    if period_end:
        try:
            period_id, period_spec = registry.resolve_period_id(str(period_end), company_cfg)
            if period_start:
                s_dt = datetime.strptime(str(period_start)[:10], "%Y-%m-%d").date()
                e_dt = datetime.strptime(str(period_end)[:10], "%Y-%m-%d").date()
                duration_days = (e_dt - s_dt).days + 1
        except ValueError:
            period_id = None

    rule: MetricMappingRule | None = registry.resolve_mapping(
        provider, concept, taxonomy=taxonomy or None, industry_id=company_cfg.industry_id
    )

    normalisation_status = "mapped"
    block_reason: str | None = None
    canonical_value: float | None = None
    canonical_unit: str | None = None
    t_factor: float | None = None
    t_note: str | None = None
    metric_id: str | None = None
    metric_cls: str | None = None
    accounting_standard = company_cfg.accounting_standard

    if rec.get("dimensions"):
        dims = rec.get("dimensions")
        if isinstance(dims, dict) and dims:
            normalisation_status = "blocked_ambiguous"
            block_reason = f"Dimensional XBRL context excluded from entity-level mapping: {dims}"

    if normalisation_status == "mapped":
        if rule is None:
            normalisation_status = "blocked_unmapped"
            block_reason = f"No verified mapping registered for {provider}:{taxonomy}:{concept} in {company_cfg.industry_id}."
        else:
            metric_id = rule.canonical_metric_id
            metric_cls = rule.metric_classification
            canonical_unit = rule.canonical_unit
            accounting_standard = rule.accounting_standard
            eff_status = rule.effective_status(company_cfg.company_id, reporting_scope)
            if eff_status in {"ambiguous", "blocked"}:
                normalisation_status = "blocked_ambiguous"
                block_reason = rule.notes or f"Mapping {rule.mapping_id} is marked {eff_status} for {company_cfg.company_id}/{reporting_scope}."
            elif eff_status == "restricted_staging_only" or restricted:
                # Staging still normalises numeric value for inspection while tagging restricted block.
                if raw_unit != rule.expected_raw_unit:
                    normalisation_status = "blocked_unit"
                    block_reason = f"Unit mismatch: expected {rule.expected_raw_unit}, got {raw_unit}."
                elif reporting_scope == "unknown":
                    normalisation_status = "blocked_ambiguous"
                    block_reason = "Source reporting_scope is 'unknown'; cannot deploy without verified scope."
                else:
                    normalisation_status = "mapped"
            if normalisation_status == "mapped":
                # Enforce period-type & duration guard so YTD/FY flows never masquerade as quarterly.
                if rule.period_type == "instant" and rec_period_type == "duration":
                    normalisation_status = "blocked_duration"
                    block_reason = f"Mapping {rule.mapping_id} requires instant point-in-time fact, got duration."
                elif rule.period_type == "duration":
                    if rec_period_type == "instant":
                        normalisation_status = "blocked_duration"
                        block_reason = f"Mapping {rule.mapping_id} requires duration flow fact, got instant."
                    elif rule.min_duration_days is not None and (
                        duration_days is None
                        or duration_days < rule.min_duration_days
                        or (rule.max_duration_days is not None and duration_days > rule.max_duration_days)
                    ):
                        normalisation_status = "blocked_duration"
                        block_reason = (
                            f"Duration mismatch ({duration_days}d): {rule.mapping_id} requires "
                            f"[{rule.min_duration_days}, {rule.max_duration_days}] days."
                        )
                elif rule.period_type == "any" and duration_days is not None and rule.min_duration_days is not None:
                    if duration_days < rule.min_duration_days or (
                        rule.max_duration_days is not None and duration_days > rule.max_duration_days
                    ):
                        normalisation_status = "blocked_duration"
                        block_reason = (
                            f"Context duration ({duration_days}d) outside [{rule.min_duration_days}, {rule.max_duration_days}] days."
                        )

            if normalisation_status == "mapped" and raw_unit != rule.expected_raw_unit:
                normalisation_status = "blocked_unit"
                block_reason = f"Expected unit {rule.expected_raw_unit} for {rule.mapping_id}, got {raw_unit}."
            if normalisation_status == "mapped" and currency and rule.currency and currency != rule.currency:
                normalisation_status = "blocked_unit"
                block_reason = f"Expected currency {rule.currency} for {rule.mapping_id}, got {currency}."

            if normalisation_status == "mapped":
                if period_id is None:
                    normalisation_status = "blocked_ambiguous"
                    block_reason = "Missing or unparseable period_end date."
                elif reporting_scope == "unknown":
                    normalisation_status = "blocked_ambiguous"
                    block_reason = "Reporting scope is 'unknown' and cannot be promoted cleanly."

            if normalisation_status == "mapped" and raw_numeric is not None:
                canonical_value, t_factor, t_note = normalize_value_with_metadata(
                    raw_numeric,
                    raw_unit=raw_unit,
                    canonical_unit=rule.canonical_unit,
                )

    obs_id = (
        build_observation_id(company_cfg.company_id, period_id, metric_id, reporting_scope, source_id)
        if normalisation_status == "mapped" and period_id and metric_id
        else f"blocked_{_stable_sha256((snapshot_id, concept, period_end, reporting_scope, source_id))[:24]}"
    )
    staged_id = f"stg_{_stable_sha256((batch_id, snapshot_id, obs_id, concept, raw_value_str, accession, period_start, period_end))[:24]}"

    evidence = (
        f"{provider.upper()} {taxonomy or ''} concept={concept} "
        f"[{period_start or 'instant'}->{period_end}] "
        f"val={raw_value_str} {raw_unit} scope={reporting_scope}"
        + (f" acc={accession}" if accession else "")
    ).strip()

    row = {
        "staged_id": staged_id,
        "observation_id": obs_id,
        "batch_id": batch_id,
        "snapshot_id": snapshot_id,
        "company_id": company_cfg.company_id,
        "industry_id": company_cfg.industry_id,
        "period_id": period_id,
        "fiscal_period_code": period_spec.fiscal_period_code if period_spec else None,
        "fiscal_year": period_spec.fiscal_year if period_spec else None,
        "period_label": period_spec.period_label if period_spec else None,
        "period_start_date": period_spec.period_start_date.isoformat() if period_spec else (str(period_start) if period_start else None),
        "period_end_date": period_spec.period_end_date.isoformat() if period_spec else (str(period_end) if period_end else None),
        "period_duration_days": duration_days,
        "source_period_start": str(period_start)[:10] if period_start else None,
        "source_period_end": str(period_end)[:10] if period_end else None,
        "source_currency": currency,
        "metric_id": metric_id,
        "metric_classification": metric_cls,
        "raw_concept": concept,
        "raw_value": raw_value_str,
        "raw_unit": raw_unit,
        "raw_numeric": raw_numeric,
        "canonical_value": canonical_value,
        "canonical_unit": canonical_unit or "UNKNOWN",
        "transformation_factor": t_factor,
        "transformation_note": t_note,
        "taxonomy": taxonomy,
        "accounting_standard": accounting_standard,
        "reporting_scope": reporting_scope,
        "scope_group": scope_group,
        "source_id": source_id,
        "source_type": source_type,
        "provider": provider,
        "source_url": source_url,
        "accession": accession,
        "publication_date": pub_date,
        "source_sha256": source_sha,
        "evidence_snippet": evidence,
        "mapping_id": rule.mapping_id if rule else None,
        "mapping_version": rule.mapping_version if rule else None,
        "extraction_method": extraction_method,
        "license_class": license_class,
        "restricted": 1 if restricted else 0,
        "deployment_eligible": 1 if (not restricted and provider not in {"yahoo", "yfinance"}) else 0,
        "normalisation_status": normalisation_status,
        "block_reason": block_reason,
        "validation_status": "blocked" if normalisation_status != "mapped" else "pending",
        "validation_notes": block_reason,
        "reconciliation_status": "pending" if normalisation_status == "mapped" else "incompatible_skipped",
        "reconciliation_notes": None,
        "reconciled_with": None,
        "approval_status": "not_eligible" if (normalisation_status != "mapped" or restricted) else "pending",
        "approved_by": None,
        "approved_at": None,
        "approval_note": None,
        "promotion_status": "unpromoted",
        "promoted_at": None,
        "supersedes_observation_id": None,
        "version_number": 1,
        "created_at": _utc_now_iso(),
    }
    return row, period_spec


def normalise_batch(
    records: list[dict[str, Any]],
    *,
    acquisition: Acquisition,
    registry: IngestionRegistry,
    company_identifier: str | None = None,
    since_period_end: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, PeriodSpec]]:
    """Normalise raw provider facts into canonical staged candidate dictionaries (pure, no DB writes)."""
    entity_hint = company_identifier or acquisition.entity
    company_cfg = registry.get_company(entity_hint)
    if acquisition.provider.strip().lower() not in company_cfg.supported_providers:
        raise ValueError(
            f"Provider {acquisition.provider!r} is not enabled for {company_cfg.company_id!r} "
            f"(supported: {company_cfg.supported_providers})."
        )

    license_dec = classify_source_license(acquisition.provider, provider_restricted=acquisition.restricted)
    filtered = [
        r
        for r in records
        if not since_period_end or not r.get("period_end") or str(r.get("period_end"))[:10] >= since_period_end
    ]
    batch_id = f"batch_{_stable_sha256((acquisition.provider, company_cfg.company_id, len(filtered)))[:16]}"
    default_source_id = (
        f"{company_cfg.company_id}_{acquisition.provider}_{acquisition.dataset}"
    )

    rows: list[dict[str, Any]] = []
    periods: dict[str, PeriodSpec] = {}
    for rec in filtered:
        snap_sha = str(rec.get("source_sha256") or _stable_sha256(rec))
        snap_id = f"snap_{_stable_sha256((acquisition.provider, company_cfg.company_id, snap_sha))[:16]}"
        row, pspec = _normalise_record(
            rec,
            acquisition=acquisition,
            registry=registry,
            company_cfg=company_cfg,
            batch_id=batch_id,
            snapshot_id=snap_id,
            license_class=license_dec.license_class,
            restricted=license_dec.restricted,
            source_id_fallback=default_source_id,
        )
        rows.append(row)
        if pspec is not None:
            periods[pspec.period_id] = pspec
    return rows, periods


def validate_staged_batch(
    rows: list[dict[str, Any]],
    *,
    registry: IngestionRegistry,
    periods: dict[str, PeriodSpec] | None = None,
) -> tuple[list[dict[str, Any]], list[ValidationIssue]]:
    """Validate mapped staged rows against core Quantour contracts without losing lineage."""
    if not rows:
        return rows, []

    industry_id = rows[0]["industry_id"]
    metric_specs = registry.get_metric_specs(industry_id)
    company_cfg = registry.get_company(rows[0]["company_id"])

    obs_candidates: list[ObservationRecord] = []
    row_by_obs_id: dict[str, dict[str, Any]] = {}
    sources_map: dict[str, SourceSpec] = {}
    periods_map: dict[str, PeriodSpec] = dict(periods or {})

    for row in rows:
        if row["normalisation_status"] != "mapped":
            continue
        pid = row["period_id"]
        if pid and pid not in periods_map and row.get("period_end_date"):
            _, pspec = registry.resolve_period_id(row["period_end_date"], company_cfg)
            periods_map[pid] = pspec

        sid = row["source_id"]
        if sid not in sources_map:
            pub_dt = None
            if row.get("publication_date"):
                try:
                    pub_dt = datetime.strptime(str(row["publication_date"])[:10], "%Y-%m-%d").date()
                except ValueError:
                    pub_dt = None
            sources_map[sid] = SourceSpec(
                source_id=sid,
                industry_id=industry_id,
                company_id=company_cfg.company_id,
                period_id=pid or "unknown",
                source_type=row["source_type"],
                publisher=company_cfg.legal_entity_name,
                title=f"{company_cfg.company_name} {row['provider'].upper()} {row['accession'] or pid or ''}".strip(),
                document_url=_ensure_https_url(row.get("source_url"), row["provider"], company_cfg.company_id),
                landing_page_url=_ensure_https_url(row.get("source_url"), row["provider"], company_cfg.company_id),
                publication_date=pub_dt,
                local_relative_path=None,
                expected_status="available",
            )

        obs = ObservationRecord(
            observation_id=row["observation_id"],
            industry_id=industry_id,
            company_id=row["company_id"],
            period_id=row["period_id"] or "unknown",
            metric_id=row["metric_id"] or "unknown",
            source_id=sid,
            raw_value=row["raw_value"],
            raw_unit=row["raw_unit"],
            canonical_value=row["canonical_value"],
            canonical_unit=row["canonical_unit"],
            reporting_scope=row["reporting_scope"],
            scope_group=row["scope_group"],
            accounting_standard=row["accounting_standard"] or company_cfg.accounting_standard,
            extraction_method=row["extraction_method"],
            source_page_number=None,
            evidence_snippet=row["evidence_snippet"],
            confidence_score=None,
            review_status="verified",
            review_reason=None,
            null_reason_type=None if row["canonical_value"] is not None else "unknown",
            transformation_factor=row["transformation_factor"],
            transformation_note=row["transformation_note"],
            validation_status="pending",
        )
        obs_candidates.append(obs)
        row_by_obs_id[row["staged_id"]] = row

    if not obs_candidates:
        return rows, []

    valid_scopes = {
        company_cfg.scope_group: [
            company_cfg.default_reporting_scope,
            f"{company_cfg.company_id}_standalone",
            f"{company_cfg.company_id}_consolidated",
        ],
        "banking_consolidated": [f"{company_cfg.company_id}_consolidated"],
        f"{company_cfg.company_id}_consolidated": [f"{company_cfg.company_id}_consolidated"],
        f"{company_cfg.company_id}_standalone": [f"{company_cfg.company_id}_standalone"],
        "jpl_standalone": ["jpl_standalone"],
        "airtel_standalone": ["airtel_standalone"],
        "vi_standalone": ["vi_standalone"],
        "unknown": ["unknown"],
    }
    issues = validate_observations(
        obs_candidates,
        list(metric_specs.values()),
        companies=[company_cfg.to_company_spec()],
        periods=list(periods_map.values()),
        sources=list(sources_map.values()),
        valid_scope_groups=valid_scopes,
    )
    valid_obs, quarantined_obs, _missing_obs = partition_observations(obs_candidates, issues)

    valid_ids = {(o.observation_id, o.evidence_snippet) for o in valid_obs}
    quarantined_reasons = {(o.observation_id, o.evidence_snippet): o.review_reason for o in quarantined_obs}

    for row in rows:
        if row["normalisation_status"] != "mapped":
            continue
        key = (row["observation_id"], row["evidence_snippet"])
        if key in valid_ids:
            row["validation_status"] = "valid"
            if row["restricted"]:
                row["approval_status"] = "not_eligible"
                row["validation_notes"] = f"Validated numerically; blocked from public promotion ({row['license_class']})."
            else:
                row["validation_notes"] = "Passed core schema, scope, unit, and range checks."
        else:
            row["validation_status"] = "quarantined"
            row["approval_status"] = "not_eligible"
            row["validation_notes"] = quarantined_reasons.get(key) or "Failed core validation rules."
    return rows, issues


def stage_provider_acquisition(
    ledger: IngestionLedger,
    acquisition: Acquisition,
    registry: IngestionRegistry,
    *,
    company_identifier: str | None = None,
    source_key: str | None = None,
    since_period_end: str | None = None,
    dry_run: bool = False,
) -> StageResult:
    """Execute Acquire -> Stage -> Normalise -> Validate incrementally without touching warehouse DB."""
    entity_hint = company_identifier or acquisition.entity
    company_cfg = registry.get_company(entity_hint)
    provider = acquisition.provider.strip().lower()
    artifact_sha = (
        acquisition.artifacts[0].sha256
        if acquisition.artifacts
        else _stable_sha256(acquisition.records)
    )
    resolved_source_key = source_key or f"{provider}:{company_cfg.company_id}:{acquisition.dataset}"
    license_dec = classify_source_license(provider, provider_restricted=acquisition.restricted)
    if since_period_end:
        since_period_end = date.fromisoformat(since_period_end).isoformat()
    selected_facts = [
        (_fact_snapshot(resolved_source_key, record), record)
        for record in acquisition.records
        if not since_period_end or not record.get("period_end") or str(record["period_end"])[:10] >= since_period_end
    ]
    selection_sha = _stable_sha256(sorted(key for key, _ in selected_facts))

    # Check whole-artifact hash first for instant incremental skip when cached payload is unchanged.
    with ledger.connect() as conn:
        existing_whole = conn.execute(
            """
            SELECT snapshot_id, revision_seq, batch_id
            FROM source_snapshots
            WHERE provider = ? AND company_id = ? AND source_key = ? AND content_sha256 = ?
                AND selection_sha256 = ? AND status = 'staged'
            ORDER BY revision_seq DESC LIMIT 1
            """,
            [provider, company_cfg.company_id, resolved_source_key, artifact_sha, selection_sha],
        ).fetchone()
        if existing_whole is not None:
            return StageResult(
                batch_id=existing_whole["batch_id"],
                provider=provider,
                company_id=company_cfg.company_id,
                skipped_unchanged=True,
                unchanged_facts_skipped=len(selected_facts),
                staged_snapshot_count=0,
                normalised_total=0,
                mapped_count=0,
                blocked_count=0,
                valid_count=0,
                quarantined_count=0,
                revision_seq=int(existing_whole["revision_seq"]),
                dry_run=dry_run,
            )

        prev_rev_row = conn.execute(
            "SELECT MAX(revision_seq) AS max_rev, snapshot_id FROM source_snapshots "
            "WHERE provider = ? AND company_id = ? AND source_key = ?",
            [provider, company_cfg.company_id, resolved_source_key],
        ).fetchone()
        next_rev = int(prev_rev_row["max_rev"] or 0) + 1
        prior_snap = prev_rev_row["snapshot_id"] if prev_rev_row and prev_rev_row["max_rev"] else None

        # Check granular sub-filing hashes (e.g. EDGAR accession or NSE filing sha) so amended/new filings
        # are ingested cleanly while unchanged individual filings inside a bundle are skipped.
        seen_sub_hashes = {
            _fact_snapshot(resolved_source_key, json.loads(r["raw_payload_json"]))
            for r in conn.execute(
                """
                SELECT raw_payload_json FROM source_snapshots
                WHERE provider = ? AND company_id = ? AND status = 'staged'
                    AND substr(source_key, 1, ?) = ? AND json_type(raw_payload_json) = 'object'
                """,
                [provider, company_cfg.company_id, len(resolved_source_key) + 1, resolved_source_key + ":"],
            ).fetchall()
        }

    records_to_process: list[dict[str, Any]] = []
    unchanged_facts_skipped = 0
    for fact_key, rec in selected_facts:
        if fact_key in seen_sub_hashes:
            unchanged_facts_skipped += 1
        else:
            records_to_process.append(rec)
            seen_sub_hashes.add(fact_key)

    batch_id = f"batch_{_stable_sha256((provider, company_cfg.company_id, resolved_source_key, artifact_sha, _utc_now_iso()))[:16]}"
    normalised_rows, periods = normalise_batch(
        records_to_process,
        acquisition=acquisition,
        registry=registry,
        company_identifier=company_cfg.company_id,
        since_period_end=since_period_end,
    )
    validated_rows, issues = validate_staged_batch(normalised_rows, registry=registry, periods=periods)

    mapped_cnt = sum(1 for r in validated_rows if r["normalisation_status"] == "mapped")
    blocked_cnt = len(validated_rows) - mapped_cnt
    valid_cnt = sum(1 for r in validated_rows if r["validation_status"] == "valid")
    quarantined_cnt = sum(1 for r in validated_rows if r["validation_status"] == "quarantined")

    if dry_run:
        return StageResult(
            batch_id=batch_id,
            provider=provider,
            company_id=company_cfg.company_id,
            skipped_unchanged=len(validated_rows) == 0 and unchanged_facts_skipped > 0,
            unchanged_facts_skipped=unchanged_facts_skipped,
            staged_snapshot_count=0 if not validated_rows else 1,
            normalised_total=len(validated_rows),
            mapped_count=mapped_cnt,
            blocked_count=blocked_cnt,
            valid_count=valid_cnt,
            quarantined_count=quarantined_cnt,
            revision_seq=next_rev,
            dry_run=True,
            preview_rows=tuple(validated_rows[:25]),
        )

    now_iso = _utc_now_iso()
    source_url = acquisition.artifacts[0].source_url if acquisition.artifacts else None
    whole_snapshot_id = f"snap_{_stable_sha256((provider, company_cfg.company_id, resolved_source_key, artifact_sha, next_rev))[:16]}"

    with ledger.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        head = conn.execute(
            "SELECT MAX(revision_seq) FROM source_snapshots WHERE provider = ? AND company_id = ? AND source_key = ?",
            [provider, company_cfg.company_id, resolved_source_key],
        ).fetchone()[0]
        if int(head or 0) + 1 != next_rev:
            raise ValueError("Another run staged this source during validation. Retry with the same cache snapshot.")
        if prior_snap:
            conn.execute(
                "UPDATE source_snapshots SET status = 'superseded' WHERE provider = ? AND company_id = ? AND source_key = ? AND status = 'staged'",
                [provider, company_cfg.company_id, resolved_source_key],
            )
        conn.execute(
            """
            INSERT INTO staging_batches (
                batch_id, provider, company_id, source_key, artifact_sha256,
                record_count, unchanged_skipped, source_url, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                batch_id,
                provider,
                company_cfg.company_id,
                resolved_source_key,
                artifact_sha,
                len(records_to_process),
                unchanged_facts_skipped,
                source_url,
                now_iso,
            ],
        )
        conn.execute(
            """
            INSERT INTO source_snapshots (
                snapshot_id, batch_id, provider, company_id, source_key,
                accession, source_url, publication_date, content_sha256, selection_sha256,
                license_class, restricted, revision_seq, prior_snapshot_id,
                status, raw_payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?)
            """,
            [
                whole_snapshot_id,
                batch_id,
                provider,
                company_cfg.company_id,
                resolved_source_key,
                None,
                source_url,
                None,
                artifact_sha,
                selection_sha,
                license_dec.license_class,
                1 if license_dec.restricted else 0,
                next_rev,
                prior_snap,
                json.dumps(records_to_process[:50], default=str),
                now_iso,
            ],
        )

        # Also record per-fact granular snapshots so future delta runs skip identical sub-filings cleanly.
        snap_count = 1
        seen_ids: set[str] = {whole_snapshot_id}
        for rec, row in zip(records_to_process, validated_rows):
            sub_key, sub_sha = _fact_snapshot(resolved_source_key, rec)
            sub_snap_id = f"snap_{_stable_sha256((provider, company_cfg.company_id, sub_key, sub_sha, next_rev))[:16]}"
            row["batch_id"] = batch_id
            row["snapshot_id"] = sub_snap_id
            if sub_snap_id not in seen_ids:
                seen_ids.add(sub_snap_id)
                snap_count += 1
                conn.execute(
                    """
                    INSERT OR IGNORE INTO source_snapshots (
                        snapshot_id, batch_id, provider, company_id, source_key,
                        accession, source_url, publication_date, content_sha256,
                        license_class, restricted, revision_seq, prior_snapshot_id,
                        status, raw_payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?)
                    """,
                    [
                        sub_snap_id,
                        batch_id,
                        provider,
                        company_cfg.company_id,
                        sub_key,
                        row["accession"],
                        row["source_url"],
                        row["publication_date"],
                        sub_sha,
                        license_dec.license_class,
                        row["restricted"],
                        next_rev,
                        None,
                        json.dumps(rec, default=str),
                        now_iso,
                    ],
                )

        if validated_rows:
            cols = list(validated_rows[0].keys())
            placeholders = ", ".join("?" for _ in cols)
            conn.executemany(
                f"INSERT OR REPLACE INTO staged_observations ({', '.join(cols)}) VALUES ({placeholders})",
                [[r[c] for c in cols] for r in validated_rows],
            )

        for idx, issue in enumerate(issues):
            issue_id = f"iss_{_stable_sha256((batch_id, idx, issue.rule_id, issue.entity_ref))[:16]}"
            conn.execute(
                """
                INSERT OR REPLACE INTO staged_validation_issues (
                    issue_id, batch_id, rule_id, severity, category,
                    entity_ref, message, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    issue_id,
                    batch_id,
                    issue.rule_id,
                    issue.severity,
                    issue.category,
                    issue.entity_ref,
                    issue.message,
                    json.dumps(issue.details, default=str),
                    now_iso,
                ],
            )

    return StageResult(
        batch_id=batch_id,
        provider=provider,
        company_id=company_cfg.company_id,
        skipped_unchanged=False,
        unchanged_facts_skipped=unchanged_facts_skipped,
        staged_snapshot_count=snap_count,
        normalised_total=len(validated_rows),
        mapped_count=mapped_cnt,
        blocked_count=blocked_cnt,
        valid_count=valid_cnt,
        quarantined_count=quarantined_cnt,
        revision_seq=next_rev,
        dry_run=False,
        preview_rows=tuple(validated_rows[:25]),
    )
