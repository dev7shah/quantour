"""Controlled approval, crash-safe recovery, and transactional warehouse promotion."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from quantour.core.database import QuantourDatabase, connect_readonly
from quantour.core.models import DownloadRecord, MetricSpec, ObservationRecord, PeriodSpec, SourceSpec
from quantour.ingestion.licensing import check_deployment_eligibility, resolve_deployment_policy
from quantour.ingestion.reconciler import comparison_context, compatible_baseline, warehouse_observation_rows
from quantour.ingestion.registry import IngestionRegistry, load_ingestion_registry
from quantour.ingestion.staging import DEFAULT_LEDGER_PATH, IngestionLedger

WAREHOUSE_AUDIT_DDLS = (
    """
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
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS observation_revisions (
        revision_id VARCHAR PRIMARY KEY,
        observation_id VARCHAR NOT NULL,
        company_id VARCHAR NOT NULL,
        period_id VARCHAR NOT NULL,
        metric_id VARCHAR NOT NULL,
        reporting_scope VARCHAR NOT NULL,
        prior_source_id VARCHAR NOT NULL,
        prior_canonical_value DOUBLE,
        prior_canonical_unit VARCHAR NOT NULL,
        prior_evidence_snippet VARCHAR,
        prior_ingested_at TIMESTAMP,
        superseded_by_observation_id VARCHAR NOT NULL,
        superseded_at TIMESTAMP NOT NULL,
        reason VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS promotion_audit_log (
        audit_id VARCHAR PRIMARY KEY,
        run_timestamp TIMESTAMP NOT NULL,
        operator VARCHAR NOT NULL,
        pre_dataset_version VARCHAR,
        post_dataset_version VARCHAR,
        inserted_count INTEGER NOT NULL,
        updated_restatement_count INTEGER NOT NULL,
        skipped_identical_count INTEGER NOT NULL,
        blocked_count INTEGER NOT NULL,
        summary_json VARCHAR NOT NULL
    )
    """,
)

_CONTEXT_EXTRA_COLUMNS = (
    ("accession", "accession VARCHAR"),
    ("taxonomy", "taxonomy VARCHAR"),
    ("concept", "concept VARCHAR"),
    ("source_url", "source_url VARCHAR"),
    ("source_sha256", "source_sha256 VARCHAR"),
)


def _ensure_warehouse_audit_schema(conn: duckdb.DuckDBPyConnection) -> None:
    for ddl in WAREHOUSE_AUDIT_DDLS:
        conn.execute(ddl)
    existing_cols = {
        row[1] for row in conn.execute("PRAGMA table_info('ingestion_observation_context')").fetchall()
    }
    for col_name, col_def in _CONTEXT_EXTRA_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE ingestion_observation_context ADD COLUMN {col_def}")


def _canonical_db_path(path: Path | str) -> str:
    return str(Path(path).expanduser().resolve())


def _begin_promotion_transaction(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise ValueError("The staging ledger is busy. Retry after the competing operation finishes.") from exc
        raise


def _claim_pending_intent(conn: sqlite3.Connection, audit_id: str) -> None:
    _begin_promotion_transaction(conn)
    intent = conn.execute("SELECT status FROM promotion_intents WHERE audit_id = ?", [audit_id]).fetchone()
    if intent is None or intent["status"] != "pending_commit":
        raise ValueError("Another recovery closed this promotion before it started. Retry promotion.")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _warehouse_version(conn: duckdb.DuckDBPyConnection) -> str:
    tables = {row[0] for row in conn.execute("SHOW TABLES").fetchall()}
    if "observations" not in tables:
        return "uninitialized"
    observation_state = conn.execute(
        "SELECT COUNT(*), COALESCE(BIT_XOR(HASH(observation_id, canonical_value, canonical_unit, ingested_at)), 0) "
        "FROM observations"
    ).fetchone()
    src_cnt = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    return hashlib.sha256(json.dumps([observation_state, src_cnt]).encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ApprovalResult:
    """Summary of reviewer approval or rejection."""

    approved_count: int
    rejected_count: int
    ineligible_count: int
    blocked_reasons: tuple[str, ...]


@dataclass(frozen=True)
class PromotionResult:
    """Audit result of a dry-run or live warehouse promotion."""

    audit_id: str
    target_db_path: str
    dry_run: bool
    pre_dataset_version: str
    post_dataset_version: str
    inserted_count: int
    updated_restatement_count: int
    skipped_identical_count: int
    blocked_unapproved_count: int
    blocked_restricted_count: int
    blocked_conflict_count: int
    blocked_overwrite_count: int
    proposed_actions: tuple[dict[str, Any], ...]
    recovered_promotions: tuple[dict[str, Any], ...] = ()


def approve_observations(
    ledger: IngestionLedger | None = None,
    *,
    company_id: str | None = None,
    staged_ids: list[str] | None = None,
    observation_ids: list[str] | None = None,
    approver: str,
    note: str = "",
    allow_restatement: bool = False,
    deployment_policy: str = "strict_licensing",
) -> ApprovalResult:
    """Explicitly approve reconciled, valid, license-eligible observations before promotion."""
    policy = resolve_deployment_policy(deployment_policy)
    ledger = ledger or IngestionLedger(DEFAULT_LEDGER_PATH)
    allowed_reconcile = {"single_source_verified", "reconciled_match", "primary_wins"}
    if allow_restatement:
        allowed_reconcile.add("restatement_pending")

    rows = ledger.fetch_observations(company_id=company_id, include_blocked=True)
    target_staged = set(staged_ids) if staged_ids else None
    target_obs = set(observation_ids) if observation_ids else None

    to_approve: list[str] = []
    blocked_reasons: list[str] = []
    ineligible = 0

    for row in rows:
        if row["promotion_status"] in {"promoted", "superseded"}:
            continue
        if target_staged is not None and row["staged_id"] not in target_staged:
            continue
        if target_obs is not None and row["observation_id"] not in target_obs:
            continue
        if row["approval_status"] in {"approved", "rejected"}:
            continue

        eligible, elig_reason = check_deployment_eligibility(
            provider=row["provider"],
            restricted=bool(row["restricted"]),
            review_status="verified",
            validation_status=row["validation_status"],
            deployment_policy=policy,
        )
        if not eligible:
            ineligible += 1
            if len(blocked_reasons) < 10:
                blocked_reasons.append(f"{row['staged_id']}: {elig_reason}")
            continue

        if row["reconciliation_status"] not in allowed_reconcile:
            ineligible += 1
            if len(blocked_reasons) < 10:
                blocked_reasons.append(
                    f"{row['staged_id']}: reconciliation_status={row['reconciliation_status']!r} not approvable."
                )
            continue

        to_approve.append(row["staged_id"])

    if to_approve:
        now_iso = _utc_now_iso()
        with ledger.connect() as conn:
            conn.executemany(
                """
                UPDATE staged_observations
                SET approval_status = 'approved',
                    approved_by = ?,
                    approved_at = ?,
                    approval_note = ?
                WHERE staged_id = ?
                """,
                [(approver, now_iso, note or "Approved for analytical promotion", sid) for sid in to_approve],
            )

    return ApprovalResult(
        approved_count=len(to_approve),
        rejected_count=0,
        ineligible_count=ineligible,
        blocked_reasons=tuple(blocked_reasons),
    )


def reject_observations(
    ledger: IngestionLedger | None = None,
    *,
    company_id: str | None = None,
    staged_ids: list[str] | None = None,
    reviewer: str,
    reason: str,
) -> ApprovalResult:
    """Explicitly reject staged observations with full audit trail."""
    ledger = ledger or IngestionLedger(DEFAULT_LEDGER_PATH)
    rows = ledger.fetch_observations(company_id=company_id, include_blocked=True)
    targets = set(staged_ids) if staged_ids else None
    to_reject = [
        r["staged_id"]
        for r in rows
        if r["promotion_status"] == "unpromoted"
        and r["approval_status"] not in {"rejected"}
        and (targets is None or r["staged_id"] in targets)
    ]
    if to_reject:
        now_iso = _utc_now_iso()
        with ledger.connect() as conn:
            conn.executemany(
                """
                UPDATE staged_observations
                SET approval_status = 'rejected',
                    approved_by = ?,
                    approved_at = ?,
                    approval_note = ?
                WHERE staged_id = ?
                """,
                [(reviewer, now_iso, reason, sid) for sid in to_reject],
            )
    return ApprovalResult(
        approved_count=0,
        rejected_count=len(to_reject),
        ineligible_count=0,
        blocked_reasons=(),
    )


def _slot(row: dict[str, Any]) -> tuple[str, str, str, str]:
    return row["company_id"], row["period_id"], row["metric_id"], row["reporting_scope"]


def _warehouse_dimensions(conn: duckdb.DuckDBPyConnection) -> dict[str, dict[Any, tuple]]:
    tables = {row[0] for row in conn.execute("SHOW TABLES").fetchall()}
    out: dict[str, dict[Any, tuple]] = {
        "industries": {},
        "companies": {},
        "reporting_periods": {},
        "entity_fiscal_periods": {},
        "metrics": {},
        "sources": {},
    }
    if "industries" in tables:
        out["industries"] = {r[0]: r[1:] for r in conn.execute("SELECT industry_id, default_currency FROM industries").fetchall()}
    if "companies" in tables:
        out["companies"] = {r[0]: r[1:] for r in conn.execute("SELECT company_id, industry_id FROM companies").fetchall()}
    if "reporting_periods" in tables:
        out["reporting_periods"] = {
            r[0]: r[1:]
            for r in conn.execute(
                "SELECT period_id, CAST(period_start_date AS VARCHAR), CAST(period_end_date AS VARCHAR) FROM reporting_periods"
            ).fetchall()
        }
    if "entity_fiscal_periods" in tables:
        out["entity_fiscal_periods"] = {
            (r[0], r[1]): r[2:]
            for r in conn.execute(
                "SELECT company_id, period_id, fiscal_period_code, fiscal_year FROM entity_fiscal_periods"
            ).fetchall()
        }
    if "metrics" in tables:
        out["metrics"] = {
            (r[0], r[1]): r[2:]
            for r in conn.execute("SELECT industry_id, metric_id, canonical_unit FROM metrics").fetchall()
        }
    if "sources" in tables:
        out["sources"] = {
            r[0]: r[1:]
            for r in conn.execute("SELECT source_id, industry_id, company_id, source_type, document_url FROM sources").fetchall()
        }
    return out


def _dimension_keys(row: dict[str, Any], reg: IngestionRegistry) -> dict[str, tuple[Any, tuple]]:
    industry = row["industry_id"]
    company = row["company_id"]
    currency = reg.get_industry_spec(industry).default_currency
    return {
        "industries": (industry, (currency,)),
        "companies": (company, (industry,)),
        "reporting_periods": (row["period_id"], (row["period_start_date"], row["period_end_date"])),
        "entity_fiscal_periods": (
            (company, row["period_id"]),
            (row["fiscal_period_code"], row["fiscal_year"]),
        ),
        "metrics": ((industry, row["metric_id"]), (row["canonical_unit"],)),
        "sources": (row["source_id"], (industry, company, row["source_type"], row["source_url"])),
    }


def _currency_matches_metric(row: dict[str, Any], registry: IngestionRegistry) -> tuple[bool, str]:
    """Ensure source currency matches canonical unit prefix / industry default currency cleanly."""
    unit = str(row.get("canonical_unit") or "").upper()
    src_curr = str(row.get("source_currency") or "").upper()
    ind_curr = registry.get_industry_spec(row["industry_id"]).default_currency.upper()
    if "_" in unit and unit.split("_", 1)[0] in {"USD", "INR", "EUR", "GBP"}:
        unit_curr = unit.split("_", 1)[0]
        if src_curr and src_curr != unit_curr:
            return False, f"Currency mismatch: source_currency={src_curr} vs canonical_unit={unit}."
        if unit_curr != ind_curr:
            return False, f"Industry currency mismatch: metric unit={unit} vs industry default_currency={ind_curr}."
    return True, ""


def _parse_date_safe(val: str | None, fallback: date) -> date:
    if not val:
        return fallback
    try:
        return datetime.strptime(str(val)[:10], "%Y-%m-%d").date()
    except ValueError:
        return fallback


def _build_models_for_row(
    row: dict[str, Any],
    registry: IngestionRegistry,
    now_ts: datetime,
) -> tuple[PeriodSpec, SourceSpec, DownloadRecord, ObservationRecord, MetricSpec]:
    company_cfg = registry.get_company(row["company_id"])
    _, period_spec = registry.resolve_period_id(row["period_end_date"], company_cfg)
    metric_specs = registry.get_metric_specs(row["industry_id"])
    metric_id = row["metric_id"]
    if metric_id not in metric_specs:
        raise KeyError(
            f"Metric {metric_id!r} not defined for industry {row['industry_id']!r} in config or adapter."
        )
    metric_spec = metric_specs[metric_id]
    source_spec = SourceSpec(
        source_id=row["source_id"],
        industry_id=row["industry_id"],
        company_id=row["company_id"],
        period_id=row["period_id"],
        source_type=row["source_type"],
        publisher=company_cfg.legal_entity_name,
        title=f"{company_cfg.company_name} {row['provider'].upper()} {row['accession'] or row['period_id']}",
        document_url=row["source_url"],
        landing_page_url=row["source_url"],
        publication_date=_parse_date_safe(row.get("publication_date"), period_spec.period_end_date),
        local_relative_path=None,
        expected_status="available",
        notes=f"Promoted via Phase 9.6 universal ingestion ({row['license_class']}; mapping={row['mapping_id']}@{row['mapping_version']}).",
    )
    download_rec = DownloadRecord(
        source_id=row["source_id"],
        download_status="cached",
        http_status=200,
        local_path=None,
        sha256_checksum=row["source_sha256"],
        file_size_bytes=None,
        page_count=None,
        downloaded_at=now_ts,
        error_message=None,
    )
    obs_rec = ObservationRecord(
        observation_id=row["observation_id"],
        industry_id=row["industry_id"],
        company_id=row["company_id"],
        period_id=row["period_id"],
        metric_id=metric_id,
        source_id=row["source_id"],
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
        review_reason=row.get("reconciliation_notes") or row.get("approval_note") or "",
        ingested_at=now_ts,
        null_reason_type=None,
        transformation_factor=row.get("transformation_factor"),
        transformation_note=row.get("transformation_note") or "",
        validation_status="valid",
    )
    return period_spec, source_spec, download_rec, obs_rec, metric_spec


def recover_pending_promotions(
    ledger: IngestionLedger | None = None,
    *,
    target_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Reconcile any interrupted promotions between DuckDB COMMIT and SQLite ledger finalize."""
    ledger = ledger or IngestionLedger(DEFAULT_LEDGER_PATH)
    with ledger.connect() as conn:
        # Take the same write lock as promotion before inspecting DuckDB.
        _begin_promotion_transaction(conn)
        intents = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM promotion_intents WHERE status IN ('pending_commit', 'committed_reconciling', 'rolled_back') "
                "ORDER BY created_at ASC"
            ).fetchall()
        ]

        if target_db_path is not None:
            wanted_path = _canonical_db_path(target_db_path)
            intents = [
                intent
                for intent in intents
                if _canonical_db_path(intent["target_db_path"]) == wanted_path
            ]

        if not intents:
            return []

        outcomes: list[dict[str, Any]] = []
        now_iso = _utc_now_iso()

        for intent in intents:
            audit_id = intent["audit_id"]
            db_path = Path(intent["target_db_path"])
            committed_row = None

            if db_path.exists():
                with connect_readonly(db_path) as rconn:
                    tables = {r[0] for r in rconn.execute("SHOW TABLES").fetchall()}
                    if "promotion_audit_log" in tables:
                        committed_row = rconn.execute(
                            "SELECT post_dataset_version, inserted_count, updated_restatement_count, "
                            "skipped_identical_count, blocked_count FROM promotion_audit_log WHERE audit_id = ?",
                            [audit_id],
                        ).fetchone()

            if committed_row is not None:
                post_ver, ins_cnt, upd_cnt, skip_cnt, blk_cnt = committed_row
                insert_ids = json.loads(intent["insert_staged_ids_json"])
                restatement_pairs = json.loads(intent["restatement_pairs_json"])
                identical_ids = json.loads(intent["identical_staged_ids_json"])
                promoted_ids = insert_ids + [p["staged_id"] for p in restatement_pairs] + identical_ids
                prior_obs_ids = [p["prior_observation_id"] for p in restatement_pairs]

                if promoted_ids:
                    conn.executemany(
                        "UPDATE staged_observations SET promotion_status = 'promoted', promoted_at = ? WHERE staged_id = ?",
                        [(now_iso, sid) for sid in promoted_ids],
                    )
                if prior_obs_ids:
                    conn.executemany(
                        "UPDATE staged_observations SET promotion_status = 'superseded' WHERE observation_id = ? AND promotion_status = 'promoted'",
                        [(oid,) for oid in prior_obs_ids],
                    )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO promotion_audit_log (
                        audit_id, target_db_path, dry_run, pre_dataset_version, post_dataset_version,
                        inserted_count, updated_restatement_count, skipped_identical_count,
                        blocked_count, operator, summary_json, created_at
                    ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        audit_id,
                        intent["target_db_path"],
                        intent["pre_dataset_version"],
                        post_ver,
                        int(ins_cnt),
                        int(upd_cnt),
                        int(skip_cnt),
                        int(blk_cnt),
                        f"{intent['operator']}[recovered]",
                        intent["proposed_actions_json"],
                        now_iso,
                    ],
                )
                conn.execute(
                    """
                    UPDATE promotion_intents
                    SET status = 'recovered',
                        post_dataset_version = ?,
                        recovery_notes = 'Recovered committed DuckDB batch into SQLite ledger cleanly.',
                        completed_at = ?
                    WHERE audit_id = ?
                    """,
                    [post_ver, now_iso, audit_id],
                )
                outcomes.append(
                    {
                        "audit_id": audit_id,
                        "recovery_status": "recovered",
                        "post_dataset_version": post_ver,
                        "finalized_staged_count": len(promoted_ids),
                    }
                )
            elif intent["status"] != "rolled_back":
                conn.execute(
                    """
                    UPDATE promotion_intents
                    SET status = 'rolled_back',
                        recovery_notes = 'No matching DuckDB audit_id found; staged rows remain unpromoted.',
                        completed_at = ?
                    WHERE audit_id = ?
                    """,
                    [now_iso, audit_id],
                )
                outcomes.append(
                    {
                        "audit_id": audit_id,
                        "recovery_status": "rolled_back",
                        "post_dataset_version": intent["pre_dataset_version"],
                        "finalized_staged_count": 0,
                    }
                )
        return outcomes


def promote_observations(
    ledger: IngestionLedger | None = None,
    registry: IngestionRegistry | None = None,
    *,
    target_db_path: Path,
    company_id: str | None = None,
    dry_run: bool = False,
    operator: str = "system",
    allow_restatement: bool = False,
    deployment_policy: str = "strict_licensing",
    simulate_failure_after_drop: bool = False,
    simulate_failure_before_commit: bool = False,
    simulate_failure_after_commit: bool = False,
) -> PromotionResult:
    """Validate authorization and transactionally, idempotently promote approved rows into DuckDB."""
    policy = resolve_deployment_policy(deployment_policy)
    ledger = ledger or IngestionLedger(DEFAULT_LEDGER_PATH)
    reg = registry or load_ingestion_registry()
    target_path = Path(_canonical_db_path(target_db_path))

    # First reconcile any prior interrupted commit BEFORE reading pending unpromoted rows.
    recovered = () if dry_run else tuple(recover_pending_promotions(ledger, target_db_path=target_path))

    pre_version = "empty"
    warehouse_rows: list[dict[str, Any]] = []
    dimensions: dict[str, dict[Any, tuple]] = {}
    if target_path.exists():
        with connect_readonly(target_path) as conn:
            pre_version = _warehouse_version(conn)
            warehouse_rows = warehouse_observation_rows(conn)
            dimensions = _warehouse_dimensions(conn)

    all_unpromoted = [
        r
        for r in ledger.fetch_observations(company_id=company_id, include_blocked=True)
        if r["promotion_status"] == "unpromoted"
    ]

    existing_by_id = {row["observation_id"]: row for row in warehouse_rows}
    verified_by_slot: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for row in warehouse_rows:
        if row["review_status"] == "verified" or row["validation_status"] == "valid":
            verified_by_slot.setdefault(_slot(row), []).append(row)
    seen_batch: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    reserved_dimensions = {table: entries.copy() for table, entries in dimensions.items()}

    blocked_unapproved = 0
    blocked_restricted = 0
    blocked_conflict = 0
    blocked_overwrite = 0

    insert_candidates: list[dict[str, Any]] = []
    restatement_candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    identical_skips: list[dict[str, Any]] = []
    proposed_actions: list[dict[str, Any]] = []

    for row in all_unpromoted:
        if row["reconciliation_status"] == "duplicate_superseded":
            continue
        if policy == "strict_licensing" and (not row["deployment_eligible"] or row["restricted"]):
            if row["restricted"] or row["approval_status"] == "approved":
                blocked_restricted += 1
                proposed_actions.append(
                    {
                        "action": "BLOCKED_RESTRICTED",
                        "staged_id": row["staged_id"],
                        "reason": f"Source ({row['license_class']}) stays in local staging.",
                    }
                )
                continue
        if row["reconciliation_status"] in {"quarantined_conflict", "agreement_without_authority_blocked"}:
            blocked_conflict += 1
            continue
        if row["approval_status"] != "approved":
            if row["normalisation_status"] == "mapped" and row["validation_status"] == "valid":
                blocked_unapproved += 1
                proposed_actions.append(
                    {
                        "action": "BLOCKED_UNAPPROVED",
                        "staged_id": row["staged_id"],
                        "metric_id": row["metric_id"],
                        "period_id": row["period_id"],
                        "reason": f"approval_status={row['approval_status']!r}; explicit approval required.",
                    }
                )
            continue
        if row["reconciliation_status"] not in {"single_source_verified", "reconciled_match", "primary_wins", "restatement_pending"}:
            blocked_conflict += 1
            continue

        # Re-enforce license & deployment gate right at promotion boundary.
        elig, reason = check_deployment_eligibility(
            provider=row["provider"],
            restricted=bool(row["restricted"]),
            review_status="verified",
            validation_status=row["validation_status"],
            deployment_policy=policy,
        )
        if not elig:
            blocked_restricted += 1
            proposed_actions.append(
                {
                    "action": "BLOCKED_LICENSE",
                    "staged_id": row["staged_id"],
                    "metric_id": row["metric_id"],
                    "period_id": row["period_id"],
                    "reason": reason,
                }
            )
            continue

        curr_ok, curr_reason = _currency_matches_metric(row, reg)
        if not curr_ok:
            blocked_overwrite += 1
            proposed_actions.append(
                {
                    "action": "BLOCKED_CURRENCY",
                    "staged_id": row["staged_id"],
                    "reason": curr_reason,
                }
            )
            continue

        key = _slot(row)
        if key in seen_batch:
            first = seen_batch[key]
            if first["canonical_value"] == row["canonical_value"] and comparison_context(first) == comparison_context(row):
                identical_skips.append(row)
            else:
                blocked_conflict += 1
                proposed_actions.append(
                    {
                        "action": "BLOCKED_CONFLICT",
                        "staged_id": row["staged_id"],
                        "reason": "Another approved fact for this slot has a different value or context.",
                    }
                )
            continue
        existing_rows = verified_by_slot.get(key, [])
        id_match = existing_by_id.get(row["observation_id"])
        existing_row = id_match or (existing_rows[0] if existing_rows else None)
        if len(existing_rows) > 1 or (id_match and existing_rows and id_match != existing_rows[0]):
            blocked_overwrite += 1
            proposed_actions.append(
                {
                    "action": "BLOCKED_OVERWRITE",
                    "staged_id": row["staged_id"],
                    "reason": "Multiple existing observations share this warehouse slot.",
                }
            )
            continue

        dimension_keys = _dimension_keys(row, reg)
        incompatible = [
            table
            for table, (key_id, spec) in dimension_keys.items()
            if reserved_dimensions.get(table, {}).get(key_id, spec) != spec
        ]
        if incompatible or (existing_row and not compatible_baseline(row, existing_row)):
            blocked_overwrite += 1
            proposed_actions.append(
                {
                    "action": "BLOCKED_OVERWRITE",
                    "staged_id": row["staged_id"],
                    "reason": (
                        f"Incompatible shared definitions: {', '.join(incompatible)}."
                        if incompatible
                        else "The existing observation has a different reporting context."
                    ),
                }
            )
            continue

        if existing_row is None:
            seen_batch[key] = row
            for table, (key_id, spec) in dimension_keys.items():
                reserved_dimensions.setdefault(table, {})[key_id] = spec
            insert_candidates.append(row)
            proposed_actions.append(
                {
                    "action": "INSERT",
                    "staged_id": row["staged_id"],
                    "observation_id": row["observation_id"],
                    "company_id": row["company_id"],
                    "period_id": row["period_id"],
                    "metric_id": row["metric_id"],
                    "reporting_scope": row["reporting_scope"],
                    "canonical_value": row["canonical_value"],
                    "canonical_unit": row["canonical_unit"],
                }
            )
            continue

        # Compare existing verified observation against approved candidate.
        same_value = (
            existing_row["canonical_value"] is not None
            and row["canonical_value"] is not None
            and abs(float(existing_row["canonical_value"]) - float(row["canonical_value"])) <= 1e-9
        )
        if same_value:
            seen_batch[key] = row
            identical_skips.append(row)
            proposed_actions.append(
                {
                    "action": "SKIP_IDENTICAL",
                    "staged_id": row["staged_id"],
                    "observation_id": row["observation_id"],
                    "existing_observation_id": existing_row["observation_id"],
                    "canonical_value": row["canonical_value"],
                }
            )
            continue

        # Different value for same verified slot: refuse silent overwrite unless explicit restatement!
        is_restatement = (
            allow_restatement
            and row["reconciliation_status"] == "restatement_pending"
            and row.get("supersedes_observation_id") == existing_row["observation_id"]
        )
        if not is_restatement:
            blocked_overwrite += 1
            proposed_actions.append(
                {
                    "action": "BLOCKED_OVERWRITE",
                    "staged_id": row["staged_id"],
                    "existing_observation_id": existing_row["observation_id"],
                    "existing_value": existing_row["canonical_value"],
                    "new_value": row["canonical_value"],
                    "reason": "Silent overwrite of verified observation blocked; pass allow_restatement=True.",
                }
            )
            continue

        seen_batch[key] = row
        for table, (key_id, spec) in dimension_keys.items():
            reserved_dimensions.setdefault(table, {})[key_id] = spec
        restatement_candidates.append((row, existing_row))
        proposed_actions.append(
            {
                "action": "RESTATE",
                "staged_id": row["staged_id"],
                "prior_observation_id": existing_row["observation_id"],
                "prior_value": existing_row["canonical_value"],
                "new_observation_id": row["observation_id"],
                "new_value": row["canonical_value"],
            }
        )

    audit_id = f"promo_{uuid.uuid4().hex[:12]}"

    if dry_run:
        return PromotionResult(
            audit_id=audit_id,
            target_db_path=str(target_path),
            dry_run=True,
            pre_dataset_version=pre_version,
            post_dataset_version=pre_version if (not insert_candidates and not restatement_candidates) else f"{pre_version}->pending_update",
            inserted_count=len(insert_candidates),
            updated_restatement_count=len(restatement_candidates),
            skipped_identical_count=len(identical_skips),
            blocked_unapproved_count=blocked_unapproved,
            blocked_restricted_count=blocked_restricted,
            blocked_conflict_count=blocked_conflict,
            blocked_overwrite_count=blocked_overwrite,
            proposed_actions=tuple(proposed_actions),
            recovered_promotions=recovered,
        )

    now_ts = _utc_now()
    now_iso = _utc_now_iso()
    post_version = pre_version

    if insert_candidates or restatement_candidates:
        # Step 1 (Outbox Intent): persist durable SQLite intent BEFORE touching DuckDB.
        restatement_pairs_meta = [
            {
                "staged_id": row["staged_id"],
                "prior_observation_id": prior["observation_id"],
                "new_observation_id": row["observation_id"],
            }
            for row, prior in restatement_candidates
        ]
        with ledger.connect() as conn:
            conn.execute(
                """
                INSERT INTO promotion_intents (
                    audit_id, target_db_path, operator, pre_dataset_version,
                    post_dataset_version, insert_staged_ids_json, restatement_pairs_json,
                    identical_staged_ids_json, blocked_count, proposed_actions_json,
                    status, recovery_notes, created_at, completed_at
                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 'pending_commit', NULL, ?, NULL)
                """,
                [
                    audit_id,
                    str(target_path),
                    operator,
                    pre_version,
                    json.dumps([r["staged_id"] for r in insert_candidates]),
                    json.dumps(restatement_pairs_meta),
                    json.dumps([r["staged_id"] for r in identical_skips]),
                    blocked_unapproved + blocked_restricted + blocked_conflict + blocked_overwrite,
                    json.dumps(proposed_actions[:50], default=str),
                    now_iso,
                ],
            )

    with ledger.connect() as conn:
        if insert_candidates or restatement_candidates:
            # Hold the ledger write lock through the DuckDB commit and the ledger update.
            _claim_pending_intent(conn, audit_id)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with QuantourDatabase(target_path, read_only=False) as db:
                existing_tables = {r[0] for r in db.conn.execute("SHOW TABLES").fetchall()}
                initialized = "observations" in existing_tables
                if not initialized:
                    db.initialize_schema()

                industries: dict[str, Any] = {}
                companies: dict[str, Any] = {}
                periods: dict[str, PeriodSpec] = {}
                entity_period_rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
                entity_base_periods: dict[tuple[str, str], PeriodSpec] = {}
                metrics: dict[tuple[str, str], MetricSpec] = {}
                sources: dict[str, SourceSpec] = {}
                download_records: dict[str, DownloadRecord] = {}
                obs_to_upsert: list[ObservationRecord] = []
                revisions_to_insert: list[tuple[Any, ...]] = []
                superseded_obs_ids: list[str] = []

                for row in insert_candidates:
                    ind_id = row["industry_id"]
                    industries.setdefault(ind_id, reg.get_industry_spec(ind_id))
                    companies.setdefault(row["company_id"], reg.get_company(row["company_id"]).to_company_spec())
                    pspec, sspec, drec, obs_rec, mspec = _build_models_for_row(row, reg, now_ts)
                    periods[pspec.period_id] = pspec
                    ekey = (row["company_id"], pspec.period_id)
                    entity_base_periods[ekey] = pspec
                    entity_period_rows.setdefault(ekey, []).append(row)
                    metrics[(mspec.industry_id, mspec.metric_id)] = mspec
                    sources[sspec.source_id] = sspec
                    download_records[drec.source_id] = drec
                    obs_to_upsert.append(obs_rec)

                for row, prior_row in restatement_candidates:
                    ind_id = row["industry_id"]
                    industries.setdefault(ind_id, reg.get_industry_spec(ind_id))
                    companies.setdefault(row["company_id"], reg.get_company(row["company_id"]).to_company_spec())
                    pspec, sspec, drec, obs_rec, mspec = _build_models_for_row(row, reg, now_ts)
                    periods[pspec.period_id] = pspec
                    ekey = (row["company_id"], pspec.period_id)
                    entity_base_periods[ekey] = pspec
                    entity_period_rows.setdefault(ekey, []).append(row)
                    metrics[(mspec.industry_id, mspec.metric_id)] = mspec
                    sources[sspec.source_id] = sspec
                    download_records[drec.source_id] = drec
                    obs_to_upsert.append(obs_rec)
                    superseded_obs_ids.append(prior_row["observation_id"])
                    revisions_to_insert.append(
                        (
                            f"rev_{uuid.uuid4().hex[:12]}",
                            prior_row["observation_id"],
                            prior_row["company_id"],
                            prior_row["period_id"],
                            prior_row["metric_id"],
                            prior_row["reporting_scope"],
                            prior_row["source_id"],
                            prior_row["canonical_value"],
                            prior_row["canonical_unit"],
                            prior_row["evidence_snippet"],
                            prior_row["ingested_at"],
                            obs_rec.observation_id,
                            now_ts,
                            row.get("reconciliation_notes") or "Restatement supersession",
                        )
                    )

                entity_periods: dict[tuple[str, str], tuple[str, PeriodSpec]] = {}
                for ekey, erows in entity_period_rows.items():
                    base_pspec = entity_base_periods[ekey]
                    end_candidates = [r["source_period_end"] for r in erows if r.get("source_period_end")]
                    start_candidates = [r["source_period_start"] for r in erows if r.get("source_period_start")]
                    actual_end = _parse_date_safe(max(end_candidates) if end_candidates else None, base_pspec.period_end_date)
                    actual_start = _parse_date_safe(min(start_candidates) if start_candidates else None, base_pspec.period_start_date)
                    entity_periods[ekey] = (
                        ekey[0],
                        PeriodSpec(
                            period_id=base_pspec.period_id,
                            fiscal_period_code=base_pspec.fiscal_period_code,
                            fiscal_year=base_pspec.fiscal_year,
                            period_label=base_pspec.period_label,
                            period_start_date=actual_start,
                            period_end_date=actual_end,
                            duration_days=max(1, (actual_end - actual_start).days + 1),
                        ),
                    )

                db.conn.execute("BEGIN TRANSACTION")
                try:
                    current_dimensions = _warehouse_dimensions(db.conn)
                    if (initialized and pre_version != _warehouse_version(db.conn)) or any(
                        entries != dimensions.get(table, {}) for table, entries in current_dimensions.items()
                    ):
                        raise ValueError("The target warehouse changed during promotion. Reconcile against it and retry.")

                    if initialized:
                        db.migrate_shared_warehouse_dimensions(
                            manage_transaction=False,
                            simulate_failure_after_drop=simulate_failure_after_drop,
                        )
                    _ensure_warehouse_audit_schema(db.conn)
                    db.upsert_industries([value for key, value in industries.items() if key not in current_dimensions["industries"]])
                    db.upsert_companies([value for key, value in companies.items() if key not in current_dimensions["companies"]])
                    db.upsert_periods([value for key, value in periods.items() if key not in current_dimensions["reporting_periods"]])
                    db.upsert_entity_fiscal_periods(list(entity_periods.values()))
                    db.upsert_metrics([value for key, value in metrics.items() if key not in current_dimensions["metrics"]])
                    db.upsert_sources(
                        [value for key, value in sources.items() if key not in current_dimensions["sources"]],
                        download_records,
                    )

                    if revisions_to_insert:
                        db.conn.executemany(
                            """
                            INSERT INTO observation_revisions (
                                revision_id, observation_id, company_id, period_id, metric_id,
                                reporting_scope, prior_source_id, prior_canonical_value,
                                prior_canonical_unit, prior_evidence_snippet, prior_ingested_at,
                                superseded_by_observation_id, superseded_at, reason
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            revisions_to_insert,
                        )
                    for old_id in superseded_obs_ids:
                        db.conn.execute("DELETE FROM observations WHERE observation_id = ?", [old_id])

                    if obs_to_upsert:
                        db.upsert_observations(obs_to_upsert)
                        new_rows = insert_candidates + [row for row, _ in restatement_candidates]
                        db.conn.executemany(
                            """
                            INSERT OR REPLACE INTO ingestion_observation_context (
                                observation_id, accession, taxonomy, concept,
                                source_period_start, source_period_end, source_currency,
                                source_url, source_sha256
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                (
                                    row["observation_id"],
                                    row.get("accession"),
                                    row.get("taxonomy"),
                                    row.get("raw_concept"),
                                    row["source_period_start"],
                                    row["source_period_end"],
                                    row["source_currency"],
                                    row.get("source_url"),
                                    row.get("source_sha256"),
                                )
                                for row in new_rows
                            ],
                        )

                    if simulate_failure_before_commit:
                        raise RuntimeError("Simulated mid-transaction failure before DuckDB COMMIT.")

                    post_version = _warehouse_version(db.conn)
                    db.conn.execute(
                        """
                        INSERT INTO promotion_audit_log (
                            audit_id, run_timestamp, operator, pre_dataset_version,
                            post_dataset_version, inserted_count, updated_restatement_count,
                            skipped_identical_count, blocked_count, summary_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            audit_id,
                            now_ts,
                            operator,
                            pre_version,
                            post_version,
                            len(insert_candidates),
                            len(restatement_candidates),
                            len(identical_skips),
                            blocked_unapproved + blocked_restricted + blocked_conflict + blocked_overwrite,
                            json.dumps(proposed_actions[:50], default=str),
                        ],
                    )
                    db.conn.execute("COMMIT")
                except Exception:
                    db.conn.execute("ROLLBACK")
                    raise
                else:
                    try:
                        from quantour.api.cache import clear_ro_cache

                        clear_ro_cache()
                    except Exception:
                        pass

            if simulate_failure_after_commit:
                raise RuntimeError("Simulated failure after DuckDB COMMIT before SQLite ledger update.")

        promoted_ids = (
            [r["staged_id"] for r in insert_candidates]
            + [r["staged_id"] for r, _ in restatement_candidates]
            + [r["staged_id"] for r in identical_skips]
        )
        prior_ledger_superseded = [p["observation_id"] for _, p in restatement_candidates]

        if promoted_ids:
            conn.executemany(
                "UPDATE staged_observations SET promotion_status = 'promoted', promoted_at = ? WHERE staged_id = ?",
                [(now_iso, sid) for sid in promoted_ids],
            )
        if prior_ledger_superseded:
            conn.executemany(
                "UPDATE staged_observations SET promotion_status = 'superseded' WHERE observation_id = ? AND promotion_status = 'promoted'",
                [(oid,) for oid in prior_ledger_superseded],
            )
        conn.execute(
            """
            INSERT INTO promotion_audit_log (
                audit_id, target_db_path, dry_run, pre_dataset_version, post_dataset_version,
                inserted_count, updated_restatement_count, skipped_identical_count,
                blocked_count, operator, summary_json, created_at
            ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                audit_id,
                str(target_path),
                pre_version,
                post_version,
                len(insert_candidates),
                len(restatement_candidates),
                len(identical_skips),
                blocked_unapproved + blocked_restricted + blocked_conflict + blocked_overwrite,
                operator,
                json.dumps(proposed_actions[:50], default=str),
                now_iso,
            ],
        )
        if insert_candidates or restatement_candidates:
            conn.execute(
                """
                UPDATE promotion_intents
                SET status = 'completed',
                    post_dataset_version = ?,
                    completed_at = ?
                WHERE audit_id = ?
                """,
                [post_version, now_iso, audit_id],
            )

    return PromotionResult(
        audit_id=audit_id,
        target_db_path=str(target_path),
        dry_run=False,
        pre_dataset_version=pre_version,
        post_dataset_version=post_version,
        inserted_count=len(insert_candidates),
        updated_restatement_count=len(restatement_candidates),
        skipped_identical_count=len(identical_skips),
        blocked_unapproved_count=blocked_unapproved,
        blocked_restricted_count=blocked_restricted,
        blocked_conflict_count=blocked_conflict,
        blocked_overwrite_count=blocked_overwrite,
        proposed_actions=tuple(proposed_actions),
        recovered_promotions=recovered,
    )
