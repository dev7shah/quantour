"""Data licensing classification, fail-closed public snapshot builder, and repository audit."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Mapping
from urllib.parse import urlsplit

from quantour.core.database import QuantourDatabase, connect_readonly
from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)
from quantour.core.public_bundle import (
    PUBLIC_BUNDLE_FILES,
    PUBLIC_CORPORATE_DB,
    PUBLIC_DB,
    PUBLIC_EVALUATION_DIR,
    PUBLIC_OVERVIEWS,
    PUBLIC_RAG_INDEX,
    PUBLIC_RAG_PROCESSED,
    PUBLIC_RAW_DIR,
    PUBLIC_REGULATORY_DB,
    PUBLIC_REGULATORY_RAG_INDEX,
    PUBLIC_REPORTS,
    PUBLIC_REPORTS_DIR,
    public_file_sha256,
)

if TYPE_CHECKING:
    from quantour.rag.schemas import DocumentChunk

DeploymentPolicyLiteral = Literal["owner_full_data", "strict_licensing"]
DEFAULT_DEPLOYMENT_POLICY: DeploymentPolicyLiteral = "owner_full_data"
SUPPORTED_DEPLOYMENT_POLICIES: frozenset[str] = frozenset({"owner_full_data", "strict_licensing"})


def resolve_deployment_policy(policy: str | None = None) -> DeploymentPolicyLiteral:
    """Resolve explicit deployment policy, defaulting to owner-selected full real-data mode."""
    raw = policy if policy is not None else os.environ.get("QUANTOUR_DEPLOYMENT_POLICY", DEFAULT_DEPLOYMENT_POLICY)
    norm = str(raw or DEFAULT_DEPLOYMENT_POLICY).strip().lower()
    if norm not in SUPPORTED_DEPLOYMENT_POLICIES:
        supported = ", ".join(sorted(SUPPORTED_DEPLOYMENT_POLICIES))
        raise ValueError(f"Unsupported deployment_policy={policy!r}; expected one of: {supported}.")
    return norm  # type: ignore[return-value]


SEC_EDGAR_VERIFIED_HOSTS: frozenset[str] = frozenset({"www.sec.gov", "data.sec.gov", "sec.gov"})


@dataclass(frozen=True)
class LicenseDecision:
    """Policy decision for a provider/source batch or staged observation."""

    provider: str
    license_class: str
    restricted: bool
    redistribution_verified: bool
    deployment_eligible: bool
    reason: str


@dataclass(frozen=True)
class AuditFinding:
    """Tracked repository artifact redistribution finding."""

    artifact_path: str
    category: str
    license_status: str  # verified_public | restricted_unresolved | derived_review_needed | historical_exposure
    finding: str


@dataclass(frozen=True)
class LicensingAuditReport:
    """Structured audit summary of tracked artifacts, git history exposure, and cache state."""

    total_tracked_data_files: int
    yahoo_tracked_count: int
    nse_tracked_xbrl_count: int
    nse_history_commit_count: int
    rbi_tracked_xlsx_count: int
    cache_ignored_in_git: bool
    unresolved_rights_count: int
    findings: tuple[AuditFinding, ...]


@dataclass(frozen=True)
class PublicSnapshotResult:
    """Public DuckDB snapshot build report with row-level lineage and owner policy accounting."""

    source_db_path: str
    output_db_path: str
    manifest_path: str
    total_source_observations: int
    included_rows: int
    excluded_rows: int
    deployment_ready: bool
    exclusion_reasons: dict[str, int]
    included_source_types: dict[str, int]
    deployment_policy: str = DEFAULT_DEPLOYMENT_POLICY
    policy_selected_by: str = "project_owner"
    strict_eligible_rows: int = 0
    unresolved_licensing_rows_included: int = 0
    original_licensing_classification: dict[str, Any] = field(default_factory=dict)


_PROVIDER_LICENSING: dict[str, LicenseDecision] = {
    "edgar": LicenseDecision(
        provider="edgar",
        license_class="public_statutory",
        restricted=False,
        redistribution_verified=True,
        deployment_eligible=True,
        reason="SEC EDGAR filings are US federal public-domain disclosures (17 U.S.C. 105) with attribution.",
    ),
    "rbi": LicenseDecision(
        provider="rbi",
        license_class="public_unverified_redistribution",
        restricted=True,
        redistribution_verified=False,
        deployment_eligible=False,
        reason="RBI releases are publicly accessible for reference but carry non-commercial/attribution terms; redistribution requires explicit clearance.",
    ),
    "issuer_ir": LicenseDecision(
        provider="issuer_ir",
        license_class="public_unverified_redistribution",
        restricted=True,
        redistribution_verified=False,
        deployment_eligible=False,
        reason="Company IR PDFs/releases are publicly downloadable but do not grant third-party redistribution permission.",
    ),
    "nse": LicenseDecision(
        provider="nse",
        license_class="exchange_restricted",
        restricted=True,
        redistribution_verified=False,
        deployment_eligible=False,
        reason="NSE Archives XBRL carries exchange terms prohibiting unauthorized commercial/public redistribution.",
    ),
    "yahoo": LicenseDecision(
        provider="yahoo",
        license_class="unofficial_restricted",
        restricted=True,
        redistribution_verified=False,
        deployment_eligible=False,
        reason="yfinance / Yahoo Finance is personal research-only and strictly excluded from public deployment.",
    ),
}


def classify_source_license(provider: str, *, provider_restricted: bool | None = None) -> LicenseDecision:
    """Return licensing policy for a provider; never treat public availability as redistribution permission."""
    norm = provider.strip().lower()
    base = _PROVIDER_LICENSING.get(
        norm,
        LicenseDecision(
            provider=norm,
            license_class="unverified_external",
            restricted=True,
            redistribution_verified=False,
            deployment_eligible=False,
            reason=f"Provider {norm!r} lacks explicit redistribution verification.",
        ),
    )
    if provider_restricted is True and base.deployment_eligible:
        return LicenseDecision(
            provider=norm,
            license_class=base.license_class,
            restricted=True,
            redistribution_verified=False,
            deployment_eligible=False,
            reason=f"{base.reason} Marked restricted by provider acquisition.",
        )
    return base


def check_deployment_eligibility(
    *,
    provider: str,
    restricted: bool,
    review_status: str,
    validation_status: str,
    source_id: str | None = None,
    deployment_policy: DeploymentPolicyLiteral | str | None = None,
) -> tuple[bool, str]:
    """Verify whether an observation may be promoted/deployed under the active deployment policy."""
    policy = resolve_deployment_policy(deployment_policy)
    norm = provider.strip().lower()
    if norm in {"yahoo", "yfinance"}:
        return False, "LICENSE_BLOCKED: yfinance / Yahoo Finance data is prohibited from warehouse promotion and public deployment."
    if norm == "synthetic_demo" or (source_id and str(source_id).strip().lower().startswith("synthetic_demo")):
        return False, "SYNTHETIC_EXCLUDED: synthetic demonstration records are excluded from real-data snapshots."

    dec = classify_source_license(norm, provider_restricted=restricted)
    if policy == "strict_licensing":
        if validation_status != "valid":
            return False, f"VALIDATION_BLOCKED: observation has validation_status={validation_status!r}."
        if review_status != "verified":
            return False, f"REVIEW_BLOCKED: observation has review_status={review_status!r} (must be 'verified')."
        if dec.restricted or not dec.redistribution_verified:
            return False, f"LICENSE_BLOCKED: provider={norm!r} lacks verified public redistribution permission ({dec.license_class})."
        return True, "Eligible for controlled warehouse promotion under strict_licensing."

    if validation_status not in {"valid", "quarantined", "missing"}:
        return False, f"VALIDATION_BLOCKED: observation has unsupported validation_status={validation_status!r}."
    if review_status not in {"verified", "needs_review", "missing"}:
        return False, f"REVIEW_BLOCKED: observation has unsupported review_status={review_status!r}."
    return (
        True,
        f"Eligible under owner_full_data policy selected by project owner (original license_class={dec.license_class!r}, redistribution_verified={dec.redistribution_verified}).",
    )


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SEC_ARCHIVE_PATH_RE = re.compile(r"^/Archives/edgar/data/\d+/.+")
_SEC_API_PATH_RE = re.compile(r"^/api/xbrl/(companyfacts/CIK\d{10}\.json|companyconcept/CIK\d{10}/[^/]+/[^/]+\.json)$")
_SOURCE_TYPE_TO_PROVIDER: dict[str, str] = {
    "edgar_filing": "edgar",
    "nse_xbrl_filing": "nse",
    "regulator_report": "rbi",
    "regulator_press_release": "rbi",
    "investor_presentation": "issuer_ir",
    "financial_results": "issuer_ir",
    "quarterly_report": "issuer_ir",
    "media_release": "issuer_ir",
    "yahoo": "yahoo",
    "yfinance": "yahoo",
}


def _is_verified_sec_edgar_url(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    if host == "www.sec.gov":
        return bool(_SEC_ARCHIVE_PATH_RE.match(parsed.path))
    if host == "data.sec.gov":
        return bool(_SEC_API_PATH_RE.match(parsed.path))
    return False


def _evaluate_row_strict(row: Mapping[str, Any]) -> tuple[bool, str]:
    """Fail-closed third-party redistribution check requiring verified public-domain SEC EDGAR provenance."""
    if row.get("validation_status") != "valid" or row.get("canonical_value") is None:
        return False, f"excluded_non_valid_{row.get('validation_status') or 'unknown'}"
    if row.get("review_status") != "verified":
        return False, f"excluded_review_{row.get('review_status') or 'unverified'}"
    if not row.get("source_id"):
        return False, "excluded_missing_source_id"

    extraction = str(row.get("extraction_method") or "").strip().lower()
    if extraction.startswith("derived_"):
        return False, f"excluded_unresolved_derived_rights:{extraction}"

    source_type = str(row.get("source_type") or "").strip().lower()
    if source_type in {"yahoo", "yfinance"} or "yahoo" in extraction:
        return False, "excluded_unofficial_yahoo"
    if source_type == "nse_xbrl_filing" or "nse_xbrl" in extraction:
        return False, "excluded_nse_exchange_restricted"

    url = str(row.get("document_url") or "").strip()
    sha = str(row.get("sha256_checksum") or "").strip().lower()
    if not _SHA256_RE.match(sha):
        return False, "excluded_malformed_checksum"
    if not url.startswith("https://"):
        return False, "excluded_incomplete_provenance"

    if source_type == "edgar_filing" and extraction.startswith("automated_edgar") and _is_verified_sec_edgar_url(url):
        return True, "verified_sec_edgar_public_domain"

    if source_type == "edgar_filing" and (urlsplit(url).hostname or "").lower() in SEC_EDGAR_VERIFIED_HOSTS:
        return False, "excluded_non_filing_sec_url"
    return False, f"excluded_unverified_redistribution_rights:{source_type or 'unknown'}"


def evaluate_row_redistribution_eligibility(
    row: Mapping[str, Any],
    *,
    deployment_policy: DeploymentPolicyLiteral | str | None = None,
) -> tuple[bool, str]:
    """Row-level eligibility check under the configured deployment policy (`owner_full_data` default or `strict_licensing`)."""
    policy = resolve_deployment_policy(deployment_policy)
    if policy == "strict_licensing":
        return _evaluate_row_strict(row)

    source_id = str(row.get("source_id") or "").strip()
    if not source_id:
        return False, "excluded_missing_source_id"

    extraction = str(row.get("extraction_method") or "").strip().lower()
    source_type = str(row.get("source_type") or "").strip().lower()
    url = str(row.get("document_url") or "").strip()
    url_host = (urlsplit(url).hostname or "").lower() if url else ""
    if source_type in {"yahoo", "yfinance"} or "yahoo" in extraction or "finance.yahoo.com" in url_host:
        return False, "excluded_unofficial_yahoo"
    if source_type == "synthetic_demo" or source_id.lower().startswith("synthetic_demo"):
        return False, "excluded_synthetic_from_real_snapshot"

    validation_status = str(row.get("validation_status") or "").strip().lower()
    if validation_status not in {"valid", "quarantined", "missing"}:
        return False, f"excluded_unsupported_validation_status:{validation_status or 'unknown'}"

    return True, f"included_owner_full_data:{source_type or 'unknown'}"


def _same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def _validate_snapshot_paths(source: Path, output: Path, manifest: Path) -> None:
    if _same_file(source, output):
        raise ValueError("Refusing in-place public snapshot: source_db_path and output_db_path refer to the same file.")
    if _same_file(manifest, source):
        raise ValueError("manifest_path cannot overwrite source_db_path.")
    if _same_file(manifest, output):
        raise ValueError("manifest_path cannot overwrite output_db_path.")
    if output.is_dir() or manifest.is_dir():
        raise ValueError("The public database and manifest paths must be files.")


def build_public_snapshot(
    source_db_path: Path,
    output_db_path: Path,
    *,
    manifest_path: Path | None = None,
    fail_if_empty: bool = False,
    deployment_policy: DeploymentPolicyLiteral | str | None = None,
) -> PublicSnapshotResult:
    """Build a public DuckDB snapshot according to `deployment_policy` (`owner_full_data` default or `strict_licensing`)."""
    policy = resolve_deployment_policy(deployment_policy)
    policy_selected_by = "project_owner" if policy == "owner_full_data" else "strict_licensing_config"
    src_path = Path(source_db_path).expanduser()
    out_path = Path(output_db_path).expanduser()
    man_path = Path(manifest_path).expanduser() if manifest_path else out_path.with_name(f"{out_path.stem}_manifest.json")
    _validate_snapshot_paths(src_path, out_path, man_path)

    conn = connect_readonly(src_path)
    try:
        tables = {r[0] for r in conn.execute("SHOW TABLES").fetchall()}
        has_entity_periods = "entity_fiscal_periods" in tables
        has_context = "ingestion_observation_context" in tables
        has_issues = "validation_issues" in tables

        obs_df = conn.execute(
            """
            SELECT o.*, s.source_type, s.document_url, s.sha256_checksum, s.download_status
            FROM observations o
            LEFT JOIN sources s ON o.source_id = s.source_id
            ORDER BY o.observation_id
            """
        ).df()

        included_rows_data: list[dict[str, Any]] = []
        exclusion_reasons: dict[str, int] = {}
        included_source_types: dict[str, int] = {}
        strict_eligible_rows = 0
        licensing_breakdown: dict[str, dict[str, Any]] = {}

        for record in obs_df.to_dict(orient="records"):
            eligible, reason = evaluate_row_redistribution_eligibility(record, deployment_policy=policy)
            if eligible:
                included_rows_data.append(record)
                stype = str(record.get("source_type") or "unknown")
                included_source_types[stype] = included_source_types.get(stype, 0) + 1
                strict_ok, strict_reason = _evaluate_row_strict(record)
                if strict_ok:
                    strict_eligible_rows += 1
                prov_key = _SOURCE_TYPE_TO_PROVIDER.get(stype, stype)
                lic_dec = classify_source_license(prov_key)
                bucket = licensing_breakdown.setdefault(
                    stype,
                    {
                        "provider_classification": prov_key,
                        "license_class": lic_dec.license_class,
                        "redistribution_verified": lic_dec.redistribution_verified,
                        "restricted": lic_dec.restricted,
                        "observation_count": 0,
                        "strict_mode_outcomes": {},
                    },
                )
                bucket["observation_count"] += 1
                outcomes = bucket["strict_mode_outcomes"]
                outcomes[strict_reason] = outcomes.get(strict_reason, 0) + 1
            else:
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

        if fail_if_empty and not included_rows_data:
            raise PermissionError(
                f"Fail-closed public snapshot aborted ({policy}): 0 of {len(obs_df)} observations qualified "
                f"(exclusions={exclusion_reasons})."
            )

        ind_ids = sorted({str(r["industry_id"]) for r in included_rows_data})
        comp_ids = sorted({str(r["company_id"]) for r in included_rows_data})
        per_ids = sorted({str(r["period_id"]) for r in included_rows_data})
        src_ids = sorted({str(r["source_id"]) for r in included_rows_data})
        met_keys = {(str(r["industry_id"]), str(r["metric_id"])) for r in included_rows_data}
        obs_ids = sorted({str(r["observation_id"]) for r in included_rows_data})

        industries_raw = conn.execute("SELECT industry_id, industry_name, description, default_currency FROM industries").fetchall()
        companies_raw = conn.execute(
            "SELECT company_id, industry_id, company_name, legal_entity_name, ticker, exchange, parent_company, "
            "reporting_fiscal_start_month, default_reporting_scope FROM companies"
        ).fetchall()
        periods_raw = conn.execute(
            "SELECT period_id, fiscal_period_code, fiscal_year, period_label, period_start_date, period_end_date, duration_days "
            "FROM reporting_periods"
        ).fetchall()
        metrics_raw = conn.execute(
            "SELECT metric_id, industry_id, metric_name, category, canonical_unit, aggregation_method, comparability_notes, expected_min, expected_max "
            "FROM metrics"
        ).fetchall()
        sources_raw = conn.execute(
            "SELECT source_id, industry_id, company_id, period_id, source_type, publisher, title, document_url, "
            "landing_page_url, publication_date, expected_status, download_status, http_status, local_path, "
            "sha256_checksum, file_size_bytes, page_count, downloaded_at, notes FROM sources"
        ).fetchall()
        entity_periods_raw = (
            conn.execute(
                "SELECT company_id, period_id, fiscal_period_code, fiscal_year, period_label, fiscal_start_date, fiscal_end_date, duration_days "
                "FROM entity_fiscal_periods"
            ).fetchall()
            if has_entity_periods
            else []
        )
        issues_raw = (
            conn.execute(
                "SELECT issue_seq, industry_id, run_timestamp, rule_id, severity, category, entity_ref, message, details_json "
                "FROM validation_issues ORDER BY issue_seq"
            ).fetchall()
            if has_issues
            else []
        )
        context_raw = (
            conn.execute("SELECT * FROM ingestion_observation_context").fetchall()
            if has_context
            else []
        )
        context_cols = [d[0] for d in conn.execute("SELECT * FROM ingestion_observation_context LIMIT 0").description] if has_context else []
    finally:
        conn.close()

    if policy == "owner_full_data" and included_rows_data:
        ind_set = set(ind_ids)
        comp_ids = sorted({str(r[0]) for r in companies_raw if r[1] in ind_set} | set(comp_ids))
        per_ids = sorted({str(r[0]) for r in periods_raw} | set(per_ids))
        met_keys = met_keys | {(str(r[1]), str(r[0])) for r in metrics_raw if r[1] in ind_set}
        extra_src_ids = {
            str(r[0])
            for r in sources_raw
            if r[1] in ind_set
            and str(r[4] or "").strip().lower() not in {"yahoo", "yfinance", "synthetic_demo"}
            and not str(r[0]).lower().startswith("synthetic_demo")
            and "finance.yahoo.com" not in str(r[7] or "").lower()
        }
        src_ids = sorted(set(src_ids) | extra_src_ids)

    unresolved_included = max(0, len(included_rows_data) - strict_eligible_rows)
    result = PublicSnapshotResult(
        source_db_path=str(src_path),
        output_db_path=str(out_path),
        manifest_path=str(man_path),
        total_source_observations=int(len(obs_df)),
        included_rows=len(included_rows_data),
        excluded_rows=int(len(obs_df)) - len(included_rows_data),
        deployment_ready=len(included_rows_data) > 0,
        exclusion_reasons=exclusion_reasons,
        included_source_types=included_source_types,
        deployment_policy=policy,
        policy_selected_by=policy_selected_by,
        strict_eligible_rows=strict_eligible_rows,
        unresolved_licensing_rows_included=unresolved_included,
        original_licensing_classification=licensing_breakdown,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    man_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_path.parent) as td:
        tmp_db = Path(td) / "snapshot.duckdb"
        with QuantourDatabase(tmp_db, read_only=False) as db:
            db.initialize_schema()
            if included_rows_data:
                ind_specs = [
                    IndustrySpec(industry_id=r[0], industry_name=r[1], description=r[2] or "", default_currency=r[3])
                    for r in industries_raw
                    if r[0] in ind_ids
                ]
                comp_specs = [
                    CompanySpec(
                        company_id=r[0],
                        industry_id=r[1],
                        company_name=r[2],
                        legal_entity_name=r[3],
                        ticker=r[4],
                        exchange=r[5],
                        parent_company=r[6],
                        reporting_fiscal_start_month=int(r[7]),
                        default_reporting_scope=r[8],
                    )
                    for r in companies_raw
                    if r[0] in comp_ids
                ]
                per_specs = [
                    PeriodSpec(
                        period_id=r[0],
                        fiscal_period_code=r[1],
                        fiscal_year=r[2],
                        period_label=r[3],
                        period_start_date=r[4],
                        period_end_date=r[5],
                        duration_days=int(r[6]),
                    )
                    for r in periods_raw
                    if r[0] in per_ids
                ]
                met_specs = [
                    MetricSpec(
                        metric_id=r[0],
                        industry_id=r[1],
                        metric_name=r[2],
                        category=r[3],
                        canonical_unit=r[4],
                        aggregation_method=r[5],
                        comparability_notes=r[6],
                        expected_min=r[7],
                        expected_max=r[8],
                    )
                    for r in metrics_raw
                    if (r[1], r[0]) in met_keys
                ]
                src_specs: list[SourceSpec] = []
                dl_recs: dict[str, DownloadRecord] = {}
                for r in sources_raw:
                    if r[0] not in src_ids:
                        continue
                    src_specs.append(
                        SourceSpec(
                            source_id=r[0],
                            industry_id=r[1],
                            company_id=r[2],
                            period_id=r[3],
                            source_type=r[4],
                            publisher=r[5],
                            title=r[6],
                            document_url=r[7],
                            landing_page_url=r[8],
                            publication_date=r[9],
                            local_relative_path=None,
                            expected_status=r[10],
                            notes=r[18] or "",
                        )
                    )
                    dl_recs[r[0]] = DownloadRecord(
                        source_id=r[0],
                        download_status=r[11],
                        http_status=r[12],
                        local_path=None,
                        sha256_checksum=r[14],
                        file_size_bytes=r[15],
                        page_count=r[16],
                        downloaded_at=r[17],
                        error_message=None,
                    )
                obs_models = [
                    ObservationRecord(
                        observation_id=str(r["observation_id"]),
                        industry_id=str(r["industry_id"]),
                        company_id=str(r["company_id"]),
                        period_id=str(r["period_id"]),
                        metric_id=str(r["metric_id"]),
                        source_id=str(r["source_id"]),
                        raw_value=None if r.get("raw_value") != r.get("raw_value") else r.get("raw_value"),
                        raw_unit=None if r.get("raw_unit") != r.get("raw_unit") else r.get("raw_unit"),
                        canonical_value=None if r.get("canonical_value") != r.get("canonical_value") else float(r["canonical_value"]),
                        canonical_unit=str(r["canonical_unit"]),
                        reporting_scope=str(r["reporting_scope"]),
                        scope_group=str(r["scope_group"]),
                        accounting_standard=str(r["accounting_standard"]),
                        extraction_method=str(r["extraction_method"]),
                        source_page_number=None if r.get("source_page_number") != r.get("source_page_number") or r.get("source_page_number") is None else int(r["source_page_number"]),
                        evidence_snippet=None if r.get("evidence_snippet") != r.get("evidence_snippet") else r.get("evidence_snippet"),
                        confidence_score=None if r.get("confidence_score") != r.get("confidence_score") or r.get("confidence_score") is None else float(r["confidence_score"]),
                        review_status=str(r["review_status"]),
                        review_reason="" if r.get("review_reason") != r.get("review_reason") or r.get("review_reason") is None else str(r["review_reason"]),
                        ingested_at=r["ingested_at"].to_pydatetime() if hasattr(r["ingested_at"], "to_pydatetime") else r["ingested_at"],
                        null_reason_type=None if r.get("null_reason_type") != r.get("null_reason_type") else r.get("null_reason_type"),
                        transformation_factor=None if r.get("transformation_factor") != r.get("transformation_factor") or r.get("transformation_factor") is None else float(r["transformation_factor"]),
                        transformation_note="" if r.get("transformation_note") != r.get("transformation_note") or r.get("transformation_note") is None else str(r["transformation_note"]),
                        validation_status=str(r["validation_status"]),
                    )
                    for r in included_rows_data
                ]
                db.upsert_industries(ind_specs)
                db.upsert_companies(comp_specs)
                db.upsert_periods(per_specs)
                db.upsert_metrics(met_specs)
                db.upsert_sources(src_specs, dl_recs)
                if entity_periods_raw:
                    efp_filtered = [
                        (
                            r[0],
                            PeriodSpec(
                                period_id=r[1],
                                fiscal_period_code=r[2],
                                fiscal_year=r[3],
                                period_label=r[4],
                                period_start_date=r[5],
                                period_end_date=r[6],
                                duration_days=int(r[7]),
                            ),
                        )
                        for r in entity_periods_raw
                        if (r[0] in comp_ids and r[1] in per_ids)
                    ]
                    if efp_filtered:
                        db.upsert_entity_fiscal_periods(efp_filtered)
                db.upsert_observations(obs_models)
                if policy == "owner_full_data" and issues_raw:
                    filtered_issues = [r for r in issues_raw if r[1] in ind_ids]
                    if filtered_issues:
                        db.conn.executemany(
                            """
                            INSERT INTO validation_issues (
                                issue_seq, industry_id, run_timestamp, rule_id, severity, category,
                                entity_ref, message, details_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            filtered_issues,
                        )
                if context_raw and context_cols:
                    filtered_ctx = [r for r in context_raw if r[0] in obs_ids]
                    if filtered_ctx:
                        placeholders = ", ".join("?" for _ in context_cols)
                        col_defs = ", ".join(
                            f"{c} VARCHAR PRIMARY KEY" if c == "observation_id" else f"{c} VARCHAR"
                            for c in context_cols
                        )
                        db.conn.execute(f"CREATE TABLE IF NOT EXISTS ingestion_observation_context ({col_defs})")
                        db.conn.executemany(
                            f"INSERT OR IGNORE INTO ingestion_observation_context ({', '.join(context_cols)}) VALUES ({placeholders})",
                            [tuple(str(v) if v is not None else None for v in row) for row in filtered_ctx],
                        )
        with tempfile.TemporaryDirectory(dir=man_path.parent) as manifest_dir:
            tmp_manifest = Path(manifest_dir) / "snapshot-manifest.json"
            tmp_manifest.write_text(
                json.dumps(
                    {
                        "generated_at": datetime.now(timezone.utc).isoformat(),
                        "source_db_path": result.source_db_path,
                        "output_db_path": result.output_db_path,
                        "deployment_policy": result.deployment_policy,
                        "policy_selected_by": result.policy_selected_by,
                        "total_source_observations": result.total_source_observations,
                        "included_rows": result.included_rows,
                        "excluded_rows": result.excluded_rows,
                        "strict_eligible_rows": result.strict_eligible_rows,
                        "unresolved_licensing_rows_included": result.unresolved_licensing_rows_included,
                        "deployment_ready": result.deployment_ready,
                        "included_source_types": result.included_source_types,
                        "original_licensing_classification": result.original_licensing_classification,
                        "exclusion_reasons": result.exclusion_reasons,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            _validate_snapshot_paths(src_path, out_path, man_path)
            tmp_db.replace(out_path)
            tmp_manifest.replace(man_path)

    return result


def audit_repository_licensing(repo_root: Path | None = None) -> LicensingAuditReport:
    """Inventory HEAD-tracked files, historical NSE XBRL exposure, and unresolved rights without rewriting history."""
    root = Path(repo_root) if repo_root else Path.cwd()
    tracked_raw = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "data/", "web/public/"],
        text=True,
    ).rstrip("\0").split("\0")
    tracked_raw = [path for path in tracked_raw if path]

    nse_hist_commits = subprocess.run(
        ["git", "-C", str(root), "rev-list", "--count", "HEAD", "--", "data/raw/banking/xbrl"],
        capture_output=True,
        text=True,
        check=False,
    )
    hist_cnt = int(nse_hist_commits.stdout.strip() or "0") if nse_hist_commits.returncode == 0 else 0

    findings: list[AuditFinding] = []
    yahoo_tracked = [p for p in tracked_raw if "yahoo" in p.lower() or "yfinance" in p.lower()]
    nse_xmls = [p for p in tracked_raw if p.startswith("data/raw/banking/xbrl/") and p.endswith(".xml")]
    rbi_xlsxs = [p for p in tracked_raw if p.startswith("data/raw/banking/rbi/") and p.endswith(".xlsx")]
    processed_or_reports = [
        p
        for p in tracked_raw
        if p.startswith(("data/processed/", "data/reports/", "data/evaluation/", "data/staging/", "data/rag/"))
        or (p.startswith("web/public/") and Path(p).suffix.lower() in {".db", ".duckdb", ".csv", ".json", ".parquet", ".xlsx", ".xml"})
    ]
    static_fe_files = [
        p
        for p in subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z", "web/src/data/"],
            text=True,
        ).rstrip("\0").split("\0")
        if p and p.endswith(".json")
    ]
    for s_rel in static_fe_files:
        s_abs = root / s_rel
        if not s_abs.is_file():
            continue
        try:
            payload = json.loads(s_abs.read_text(encoding="utf-8"))
        except Exception:
            findings.append(
                AuditFinding(
                    artifact_path=s_rel,
                    category="frontend_static_data",
                    license_status="restricted_unresolved",
                    finding="Unparseable static JSON asset in web/src/data/; cannot verify synthetic/public eligibility.",
                )
            )
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("is_synthetic_demo"), bool):
            findings.append(
                AuditFinding(
                    artifact_path=s_rel,
                    category="frontend_static_data",
                    license_status="restricted_unresolved",
                    finding="Frontend static fallback JSON must declare boolean is_synthetic_demo and valid data_origin.",
                )
            )
            continue
        fe_origin = payload.get("data_origin")
        fe_policy = payload.get("deployment_policy")
        valid_synthetic = payload.get("is_synthetic_demo") is True and fe_origin == "synthetic_demo"
        valid_verified = payload.get("is_synthetic_demo") is False and fe_origin == "verified_public"
        valid_owner_full = (
            payload.get("is_synthetic_demo") is False
            and fe_origin == "owner_full_data"
            and fe_policy == "owner_full_data"
        )
        if not (valid_synthetic or valid_verified or valid_owner_full):
            findings.append(
                AuditFinding(
                    artifact_path=s_rel,
                    category="frontend_static_data",
                    license_status="restricted_unresolved",
                    finding=(
                        "Frontend static fallback JSON must truthfully identify either synthetic_demo "
                        "(is_synthetic_demo=true), verified_public (is_synthetic_demo=false), or "
                        "owner_full_data (is_synthetic_demo=false, deployment_policy='owner_full_data')."
                    ),
                )
            )
        elif valid_owner_full:
            findings.append(
                AuditFinding(
                    artifact_path=s_rel,
                    category="derived_analytical_artifacts",
                    license_status="derived_review_needed",
                    finding=(
                        "Real-warehouse static fallback preview selected under owner_full_data policy; "
                        "original source attribution preserved and unresolved redistribution rights remain not_verified."
                    ),
                )
            )

    tracked_cache = [p for p in tracked_raw if p.startswith("data/provider_cache/")]
    if tracked_cache:
        findings.append(
            AuditFinding(
                artifact_path=f"data/provider_cache/ ({len(tracked_cache)} tracked files)",
                category="tracked_provider_cache",
                license_status="restricted_unresolved",
                finding="The provider cache can contain restricted payloads and must stay local.",
            )
        )

    for p in yahoo_tracked:
        findings.append(
            AuditFinding(
                artifact_path=p,
                category="restricted_provider",
                license_status="restricted_unresolved",
                finding="Restricted yfinance/Yahoo data must not be tracked in git.",
            )
        )

    if nse_xmls:
        findings.append(
            AuditFinding(
                artifact_path=f"data/raw/banking/xbrl/*.xml ({len(nse_xmls)} files in HEAD)",
                category="exchange_xbrl_mirror",
                license_status="restricted_unresolved",
                finding=(
                    "UNRESOLVED REDISTRIBUTION RIGHTS: NSE corporate XBRL filings (nsearchives.nseindia.in) "
                    "are tracked in HEAD; NSE Website Terms prohibit unauthorized public/commercial redistribution."
                ),
            )
        )
    elif hist_cnt > 0:
        findings.append(
            AuditFinding(
                artifact_path=f"git history ({hist_cnt} commits touching data/raw/banking/xbrl)",
                category="exchange_xbrl_historical_exposure",
                license_status="historical_exposure",
                finding=(
                    "NSE XBRL XMLs are untracked in HEAD and git-ignored for local-only use, but remain in "
                    f"{hist_cnt} earlier Git commit(s); full removal from prior refs requires authorized history rewrite."
                ),
            )
        )

    if rbi_xlsxs:
        findings.append(
            AuditFinding(
                artifact_path=f"data/raw/banking/rbi/*.xlsx ({len(rbi_xlsxs)} files)",
                category="central_bank_statistics",
                license_status="derived_review_needed",
                finding="RBI workbooks are publicly accessible but carry non-commercial/attribution terms; verify rights before public bundle release.",
            )
        )

    if processed_or_reports:
        findings.append(
            AuditFinding(
                artifact_path=f"Tracked derived artifacts ({len(processed_or_reports)} files)",
                category="derived_analytical_artifacts",
                license_status="derived_review_needed",
                finding=(
                    "UNRESOLVED DERIVED-DATA RIGHTS: Contains zero yfinance rows, but derives from SEBI/NSE XBRL, "
                    "RBI workbooks, and company IR PDFs. Excluded by default in build-public-snapshot (fail-closed)."
                ),
            )
        )

    check_ignore = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "--no-index", "-q", "data/provider_cache/"],
        check=False,
    )
    cache_ignored = check_ignore.returncode == 0
    if not cache_ignored:
        findings.append(
            AuditFinding(
                artifact_path="data/provider_cache/",
                category="git_ignore_policy",
                license_status="restricted_unresolved",
                finding="data/provider_cache/ is NOT ignored by git; add it to .gitignore immediately.",
            )
        )

    unresolved_cnt = sum(
        1
        for f in findings
        if f.license_status in {"restricted_unresolved", "derived_review_needed", "historical_exposure"}
    )
    return LicensingAuditReport(
        total_tracked_data_files=sum(p.startswith("data/") for p in tracked_raw),
        yahoo_tracked_count=len(yahoo_tracked),
        nse_tracked_xbrl_count=len(nse_xmls),
        nse_history_commit_count=hist_cnt,
        rbi_tracked_xlsx_count=len(rbi_xlsxs),
        cache_ignored_in_git=cache_ignored,
        unresolved_rights_count=unresolved_cnt,
        findings=tuple(findings),
    )


def serialize_audit_report(report: LicensingAuditReport) -> dict[str, Any]:
    """Serialize licensing report cleanly for CLI JSON output or docs."""
    return {
        "total_tracked_data_files": report.total_tracked_data_files,
        "yahoo_tracked_count": report.yahoo_tracked_count,
        "nse_tracked_xbrl_count": report.nse_tracked_xbrl_count,
        "nse_history_commit_count": report.nse_history_commit_count,
        "rbi_tracked_xlsx_count": report.rbi_tracked_xlsx_count,
        "cache_ignored_in_git": report.cache_ignored_in_git,
        "unresolved_rights_count": report.unresolved_rights_count,
        "findings": [
            {
                "artifact_path": f.artifact_path,
                "category": f.category,
                "license_status": f.license_status,
                "finding": f.finding,
            }
            for f in report.findings
        ],
    }


@dataclass(frozen=True)
class PublicDeploymentBundleResult:
    """Comprehensive public deployment bundle report across DB, RAG, exports, reports, eval, and frontend assets."""

    bundle_dir: str
    output_db_path: str
    manifest_path: str
    static_overview_path: str | None
    dataset_version: str
    generated_at: str
    data_origin: str  # owner_full_data | verified_public | synthetic_demo | empty
    is_synthetic_demo: bool
    source_observations_total: int
    included_observations: int
    excluded_observations: int
    rag_chunks_included: int
    rag_chunks_excluded: int
    static_exports_included: int
    static_exports_excluded: int
    reports_included: int
    reports_excluded: int
    evaluation_included: int
    evaluation_excluded: int
    frontend_assets_audited: int
    frontend_assets_flagged: int
    exclusion_reasons: dict[str, int]
    warnings: tuple[str, ...]
    deployment_policy: str = DEFAULT_DEPLOYMENT_POLICY
    policy_selected_by: str = "project_owner"
    rbi_workbooks_included: int = 0
    strict_eligible_observations: int = 0
    unresolved_licensing_observations_included: int = 0
    regulatory_observations_included: int = 0
    regulatory_rag_chunks_included: int = 0
    regulatory_data_origin: str = "absent"
    is_synthetic_regulatory: bool = False
    corporate_events_included: int = 0
    corporate_data_origin: str = "absent"


def _build_explicit_synthetic_demo_db(output_db_path: Path) -> tuple[int, dict[str, int]]:
    """Populate an explicitly labelled synthetic multi-industry demonstration DuckDB snapshot."""
    from quantour.core.database import QuantourDatabase
    from quantour.core.models import DownloadRecord, ObservationRecord, SourceSpec
    from quantour.industries.registry import get_adapter

    output_db_path.parent.mkdir(parents=True, exist_ok=True)
    if output_db_path.exists():
        output_db_path.unlink()

    now_ts = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)
    telecom = get_adapter("telecom")
    banking = get_adapter("banking")
    all_periods = telecom.get_periods()

    synthetic_sources: list[SourceSpec] = []
    synthetic_downloads: dict[str, DownloadRecord] = {}
    synthetic_obs: list[ObservationRecord] = []

    def _register_synthetic_source(
        *,
        source_id: str,
        industry_id: str,
        company_id: str,
        period: Any,
        label: str,
    ) -> None:
        synthetic_sources.append(
            SourceSpec(
                source_id=source_id,
                industry_id=industry_id,
                company_id=company_id,
                period_id=period.period_id,
                source_type="synthetic_demo",
                publisher="Quantour Synthetic Demonstration Generator",
                title=f"SYNTHETIC DEMO — Illustrative {label} Profile ({company_id.upper()} {period.period_id})",
                document_url=None,
                landing_page_url="https://github.com/dev7shah/quantour",
                publication_date=period.period_end_date,
                local_relative_path=None,
                expected_status="available",
                notes="SYNTHETIC DEMONSTRATION DATA — NOT REPORTED FINANCIALS.",
            )
        )
        synthetic_downloads[source_id] = DownloadRecord(
            source_id=source_id,
            download_status="synthetic_demo",
            http_status=None,
            local_path=None,
            sha256_checksum=None,
            file_size_bytes=None,
            page_count=None,
            downloaded_at=now_ts,
        )

    telecom_series = {
        "jio": {
            "scope": "rjil_standalone",
            "rev_base": 29500.0,
            "rev_step": 750.0,
            "margin_base": 52.0,
            "arpu_base": 202.0,
            "subs_base": 470.0,
            "capex_base": 5200.0,
            "share_base": 40.5,
        },
        "airtel": {
            "scope": "airtel_india",
            "rev_base": 33800.0,
            "rev_step": 920.0,
            "margin_base": 56.5,
            "arpu_base": 240.0,
            "subs_base": 356.0,
            "capex_base": 7100.0,
            "share_base": 34.2,
        },
        "vi": {
            "scope": "consolidated_india",
            "rev_base": 10900.0,
            "rev_step": 140.0,
            "margin_base": 41.0,
            "arpu_base": 168.0,
            "subs_base": 205.0,
            "capex_base": 1950.0,
            "share_base": 18.1,
        },
    }
    banking_series = {
        "hdfc": {"scope": "hdfc_standalone", "nii": 31800.0, "nim": 3.45, "dep": 2650000.0, "adv": 2580000.0, "pat": 17200.0, "gnpa": 1.25, "nnpa": 0.36, "pcr": 71.0, "casa": 34.0, "crar": 19.2, "cet1": 17.2, "roa": 1.85, "cti": 40.2},
        "icici": {"scope": "icici_standalone", "nii": 21200.0, "nim": 4.22, "dep": 1590000.0, "adv": 1360000.0, "pat": 12400.0, "gnpa": 1.82, "nnpa": 0.41, "pcr": 77.5, "casa": 41.2, "crar": 16.5, "cet1": 15.8, "roa": 2.35, "cti": 38.6},
        "axis": {"scope": "axis_standalone", "nii": 13800.0, "nim": 3.48, "dep": 1150000.0, "adv": 1040000.0, "pat": 6900.0, "gnpa": 1.44, "nnpa": 0.38, "pcr": 74.0, "casa": 40.1, "crar": 16.9, "cet1": 14.5, "roa": 1.65, "cti": 45.8},
    }

    with QuantourDatabase(output_db_path) as db:
        db.initialize_schema()
        db.upsert_industries([telecom.get_industry(), banking.get_industry()])
        db.upsert_companies(telecom.get_companies() + banking.get_companies())
        db.upsert_periods(all_periods)
        db.upsert_metrics(telecom.get_metrics() + banking.get_metrics())

        telecom_units = {m.metric_id: m.canonical_unit for m in telecom.get_metrics()}
        banking_units = {m.metric_id: m.canonical_unit for m in banking.get_metrics()}

        for p_idx, period in enumerate(all_periods):
            for cid, spec in telecom_series.items():
                sid = f"syn_telecom_{cid}_{period.period_id}".replace("-", "_").lower()
                _register_synthetic_source(
                    source_id=sid,
                    industry_id="telecom",
                    company_id=cid,
                    period=period,
                    label="Telecom",
                )
                rev = round(spec["rev_base"] + p_idx * spec["rev_step"], 2)
                margin = round(spec["margin_base"] + p_idx * 0.25, 2)
                ebitda = round(rev * (margin / 100.0), 2)
                vals = {
                    "revenue": rev,
                    "ebitda": ebitda,
                    "ebitda_margin": margin,
                    "arpu": round(spec["arpu_base"] + p_idx * 5.2, 2),
                    "subscribers": round(spec["subs_base"] + (p_idx * (3.2 if cid != "vi" else -1.5)), 2),
                    "capex": round(spec["capex_base"] + p_idx * 120.0, 2),
                    "market_share": round(spec["share_base"] + (p_idx * (0.15 if cid != "vi" else -0.25)), 2),
                }
                for mid, val in vals.items():
                    sg = "trai_regulatory_wireless" if mid == "market_share" else "india_operator_reported"
                    rs = "trai_wireless_total" if mid == "market_share" else spec["scope"]
                    synthetic_obs.append(
                        ObservationRecord(
                            observation_id=f"syn_{cid}_{period.period_id}_{mid}_{rs}",
                            industry_id="telecom",
                            company_id=cid,
                            period_id=period.period_id,
                            metric_id=mid,
                            source_id=sid,
                            raw_value=str(val),
                            raw_unit=telecom_units.get(mid, "INR_CRORE"),
                            canonical_value=val,
                            canonical_unit=telecom_units.get(mid, "INR_CRORE"),
                            reporting_scope=rs,
                            scope_group=sg,
                            accounting_standard="SYNTHETIC_DEMO (Not Reported Disclosures)",
                            extraction_method="synthetic_demo_generator",
                            source_page_number=None,
                            evidence_snippet="SYNTHETIC DEMONSTRATION DATA — NOT REPORTED COMPANY FINANCIALS.",
                            confidence_score=None,
                            review_status="synthetic_demo",
                            review_reason="Synthetic demonstration fallback when third-party disclosure rights are unresolved.",
                            ingested_at=now_ts,
                            null_reason_type=None,
                            transformation_factor=1.0,
                            transformation_note="synthetic_demo_record",
                            validation_status="valid",
                        )
                    )

            for cid, bspec in banking_series.items():
                sid = f"syn_banking_{cid}_{period.period_id}".replace("-", "_").lower()
                _register_synthetic_source(
                    source_id=sid,
                    industry_id="banking",
                    company_id=cid,
                    period=period,
                    label="Banking",
                )
                dep = round(bspec["dep"] * (1.0 + p_idx * 0.025), 2)
                adv = round(bspec["adv"] * (1.0 + p_idx * 0.024), 2)
                bvals = {
                    "net_interest_income": round(bspec["nii"] * (1.0 + p_idx * 0.018), 2),
                    "net_interest_margin": round(bspec["nim"] - p_idx * 0.02, 2),
                    "deposits": dep,
                    "advances": adv,
                    "credit_to_deposit_ratio": round((adv / dep) * 100.0, 2),
                    "casa_ratio": round(bspec["casa"] - p_idx * 0.2, 2),
                    "profit_after_tax": round(bspec["pat"] * (1.0 + p_idx * 0.022), 2),
                    "gross_npa_ratio": round(max(0.5, bspec["gnpa"] - p_idx * 0.03), 2),
                    "net_npa_ratio": round(max(0.15, bspec["nnpa"] - p_idx * 0.01), 2),
                    "provision_coverage_ratio": round(bspec["pcr"] + p_idx * 0.3, 2),
                    "cost_to_income_ratio": round(bspec["cti"] - p_idx * 0.15, 2),
                    "roa": round(bspec["roa"], 2),
                    "crar": round(bspec["crar"], 2),
                    "cet1_ratio": round(bspec["cet1"], 2),
                }
                for mid, val in bvals.items():
                    synthetic_obs.append(
                        ObservationRecord(
                            observation_id=f"syn_{cid}_{period.period_id}_{mid}_{bspec['scope']}",
                            industry_id="banking",
                            company_id=cid,
                            period_id=period.period_id,
                            metric_id=mid,
                            source_id=sid,
                            raw_value=str(val),
                            raw_unit=banking_units.get(mid, "INR_CRORE"),
                            canonical_value=val,
                            canonical_unit=banking_units.get(mid, "INR_CRORE"),
                            reporting_scope=bspec["scope"],
                            scope_group="banking_standalone",
                            accounting_standard="SYNTHETIC_DEMO (Not Reported Disclosures)",
                            extraction_method="synthetic_demo_generator",
                            source_page_number=None,
                            evidence_snippet="SYNTHETIC DEMONSTRATION DATA — NOT REPORTED COMPANY FINANCIALS.",
                            confidence_score=None,
                            review_status="synthetic_demo",
                            review_reason="Synthetic demonstration fallback when third-party disclosure rights are unresolved.",
                            ingested_at=now_ts,
                            null_reason_type=None,
                            transformation_factor=1.0,
                            transformation_note="synthetic_demo_record",
                            validation_status="valid",
                        )
                    )

        db.upsert_sources(synthetic_sources, download_records=synthetic_downloads)
        db.upsert_observations(synthetic_obs)
    return len(synthetic_obs), {"synthetic_demo": len(synthetic_obs)}


def _synthetic_demo_chunks(db_path: Path) -> list[DocumentChunk]:
    from quantour.rag.schemas import DocumentChunk

    with QuantourDatabase(db_path, read_only=True) as db:
        sources = db.conn.execute(
            """
            SELECT s.source_id, s.industry_id, s.company_id, c.company_name, s.title,
                   s.publisher, s.period_id, s.publication_date
            FROM sources s
            JOIN companies c ON c.industry_id = s.industry_id AND c.company_id = s.company_id
            JOIN reporting_periods p ON p.period_id = s.period_id
            WHERE s.source_type = 'synthetic_demo'
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY s.industry_id, s.company_id
                ORDER BY p.period_end_date DESC, s.source_id
            ) = 1
            ORDER BY s.source_id
            """
        ).fetchall()

    chunks = []
    for source_id, industry, company_id, company, title, publisher, period, published in sources:
        metric_summary = (
            "revenue, EBITDA, ARPU and subscribers"
            if industry == "telecom"
            else "deposits, advances, net interest income and asset quality"
        )
        passage = (
            f"SYNTHETIC DEMONSTRATION. This illustrative {company} profile for {period} uses generated "
            f"{industry} observations for {metric_summary}. The sample supports period and peer comparisons "
            "within a consistent reporting scope. Peer aggregates describe the companies covered in the "
            "demo. Use source citations to trace each observation to the synthetic dataset."
        )
        chunks.append(
            DocumentChunk(
                chunk_id=f"demo_{source_id}",
                source_id=source_id,
                industry_id=industry,
                company_id=company_id,
                company_name=company,
                document_title=title,
                publisher=publisher,
                reporting_period=period,
                publication_date=published.isoformat() if published else None,
                page_numbers=[1],
                page_start=1,
                page_end=1,
                section_heading="Synthetic methodology and coverage",
                document_type="synthetic_demo",
                chunk_type="narrative",
                extraction_quality_status="good",
                token_count=len(passage.split()),
                char_count=len(passage),
                chunk_index_in_source=0,
                content_hash=hashlib.sha256(passage.encode("utf-8")).hexdigest(),
                text=passage,
                retrieval_text=passage,
            )
        )
    return chunks


def _build_synthetic_report_presets(
    db: QuantourDatabase,
    bundle_dir: Path,
    latest_periods: dict[str, str],
) -> list[dict[str, Any]]:
    from quantour.reports.orchestrator import generate_research_report
    from quantour.reports.schemas import ReportConfig, compute_report_content_sha256
    from quantour.reports.templates import get_report_template

    reports = []
    for industry, report_type in (
        ("telecom", "quarterly_industry_benchmark"),
        ("banking", "quarterly_banking_benchmark"),
    ):
        template = get_report_template(report_type)
        for rag_enabled in (True, False):
            config = ReportConfig(
                industry_id=industry,
                report_type=report_type,
                company_ids=template.default_companies,
                reporting_period=latest_periods[industry],
                comparison_period=None,
                metrics=template.default_metrics,
                reporting_scope=template.default_scope_group,
                include_rag_evidence=rag_enabled,
            )
            artifact = generate_research_report(
                config,
                db=db,
                db_path=db.db_path,
                rag_index_dir=bundle_dir / PUBLIC_RAG_INDEX,
                rag_processed_dir=bundle_dir / PUBLIC_RAG_PROCESSED,
                rag_retrieval_mode="bm25_only",
                rag_embedding_backend="disabled",
            )
            if not artifact.validation.validation_passed:
                findings = [f"{f.code}:{f.message}" for f in artifact.validation.findings[:5]]
                raise RuntimeError(
                    f"Synthetic preset report '{artifact.report_id}' failed automated verification: {findings}"
                )
            artifact.report_title = f"Synthetic demonstration — {artifact.report_title}"
            artifact.limitations.insert(0, "SYNTHETIC DEMONSTRATION DATA. Financial results are illustrative.")
            artifact.content_sha256 = compute_report_content_sha256(artifact)
            reports.append(artifact.model_dump(mode="json"))
    return reports


def _build_explicit_synthetic_regulatory_bundle(
    reg_db_out: Path,
    reg_rag_out: Path,
) -> tuple[int, int]:
    """Populate an explicitly labelled SYNTHETIC_DEMO Part 3 regulatory DB & BM25 RAG index for clean public builds."""
    from datetime import date, timedelta
    from quantour.rag.index_store import build_and_save_index
    from quantour.rag.schemas import ChunkerConfig, DocumentChunk, EmbeddingConfig
    from quantour.regulatory.models import (
        MonetaryPolicyEventRecord,
        RegulatoryDocumentRecord,
        RegulatoryObservationRecord,
    )
    from quantour.regulatory.providers.base import make_stable_reg_id
    from quantour.regulatory.registry import get_regulatory_registry
    from quantour.regulatory.storage import RegulatoryStore

    registry = get_regulatory_registry()
    store = RegulatoryStore(db_path=reg_db_out, read_only=False, registry=registry)
    store.ensure_initialized()

    meta_warn = {
        "is_synthetic_demo": True,
        "warning": "SYNTHETIC DEMONSTRATION DATA — NOT OFFICIAL RBI/FBIL/TRAI STATISTICS.",
    }
    now = datetime.now(timezone.utc)
    obs: list[RegulatoryObservationRecord] = []

    def _add_obs(
        sid: str,
        obs_d: date,
        orig_val: float,
        *,
        operator_id: str | None = None,
        scope_override: str | None = None,
        pub_d: date | None = None,
    ) -> None:
        spec = registry.require(sid)
        scope = scope_override or spec.reporting_scope
        period_str = f"{obs_d.year:04d}-{obs_d.month:02d}" if spec.observation_frequency in {"monthly", "quarterly"} else obs_d.isoformat()
        oid = make_stable_reg_id("synthreg", sid, obs_d.isoformat(), scope, operator_id or "")
        obs.append(
            RegulatoryObservationRecord(
                observation_id=oid,
                series_id=sid,
                category=spec.category,
                observation_date=obs_d,
                period_id=period_str,
                observation_frequency=spec.observation_frequency,
                entity_scope=spec.geographic_scope if operator_id is None else f"operator:{operator_id}",
                operator_id=operator_id,
                geography_id=spec.geographic_scope,
                reporting_scope=scope,
                original_value=float(orig_val),
                canonical_value=round(float(orig_val) * float(spec.unit_scale), 6),
                original_unit=spec.original_unit,
                canonical_unit=spec.canonical_unit,
                scaling_factor=float(spec.unit_scale),
                sign_convention=spec.sign_convention,
                publication_date=pub_d or obs_d,
                acquired_at_utc=now,
                source_institution="Quantour Synthetic Regulatory Demo",
                source_provider="synthetic_demo",
                source_url="synthetic://quantour/regulatory_demo",
                methodology_version="synthetic_demo_v1",
                table_reference="SYNTHETIC_DEMO",
                validation_status="valid",
                metadata=dict(meta_warn),
            )
        )

    # 25 weekday FX sessions spanning Nov-Dec 2026
    fx_start = date(2026, 10, 26)
    day_idx = 0
    for step in range(42):
        d = fx_start + timedelta(days=step)
        if d.weekday() >= 5:
            continue
        _add_obs("fx_usd_inr_ref", d, round(91.10 + (day_idx * 0.04), 4))
        _add_obs("fx_eur_inr_ref", d, round(98.40 + (day_idx * 0.03), 4))
        _add_obs("fx_gbp_inr_ref", d, round(115.20 + (day_idx * 0.05), 4))
        _add_obs("fx_jpy_inr_ref", d, round(59.60 + (day_idx * 0.02), 4))
        day_idx += 1

    # Policy rates & MPC events (spaced so T0 and T+5 exist after Nov 10 MPC decision)
    for d_pol, repo, sdf, msf in (
        (date(2026, 6, 5), 5.50, 5.25, 5.75),
        (date(2026, 11, 10), 5.25, 5.00, 5.50),
    ):
        _add_obs("policy_repo_rate", d_pol, repo)
        _add_obs("sdf_rate", d_pol, sdf)
        _add_obs("msf_rate", d_pol, msf)
        _add_obs("bank_rate", d_pol, msf)
        _add_obs("crr_ratio", d_pol, 4.0)
        _add_obs("slr_ratio", d_pol, 18.0)

    store.upsert_policy_events(
        [
            MonetaryPolicyEventRecord(
                event_id="synth_mpc_2026_11",
                meeting_reference="SYNTHETIC MPC 2026-11",
                event_type="mpc_resolution",
                policy_instrument="Policy Repo Rate",
                announcement_date=date(2026, 11, 10),
                effective_date=date(2026, 11, 10),
                previous_rate=5.50,
                new_rate=5.25,
                change_bps=-25.0,
                stance="Neutral",
                confirmation_status="completed",
                title="SYNTHETIC DEMO: MPC Resolution — Repo Rate Adjusted to 5.25%",
                summary="Synthetic demonstration MPC decision for clean container smoke validation.",
                source_institution="Quantour Synthetic Regulatory Demo",
                source_url="synthetic://quantour/regulatory_demo/mpc",
                acquired_at_utc=now,
                metadata=dict(meta_warn),
            ),
            MonetaryPolicyEventRecord(
                event_id="synth_mpc_2026_06",
                meeting_reference="SYNTHETIC MPC 2026-06",
                event_type="policy_rate_change",
                policy_instrument="Policy Repo Rate",
                announcement_date=date(2026, 6, 5),
                effective_date=date(2026, 6, 5),
                previous_rate=6.00,
                new_rate=5.50,
                change_bps=-50.0,
                stance="Neutral",
                confirmation_status="completed",
                title="SYNTHETIC DEMO: Policy Repo Rate 5.50%",
                summary="Synthetic demonstration historical rate point.",
                source_institution="Quantour Synthetic Regulatory Demo",
                source_url="synthetic://quantour/regulatory_demo/mpc_jun",
                acquired_at_utc=now,
                metadata=dict(meta_warn),
            ),
        ]
    )

    # Liquidity, money markets & yields
    for d_l, net_l, dur_l, wacr, treps in (
        (date(2026, 11, 20), -18500.0, 42000.0, 5.20, 5.18),
        (date(2026, 11, 27), -22400.0, 45000.0, 5.22, 5.19),
    ):
        _add_obs("net_liquidity_outstanding", d_l, net_l)
        _add_obs("net_durable_liquidity", d_l, dur_l)
        _add_obs("wacr_call_rate", d_l, wacr)
        _add_obs("treps_overnight_rate", d_l, treps)
        _add_obs("market_repo_overnight_rate", d_l, treps + 0.02)

    for sid, yv in (
        ("tbill_91d_yield", 6.32),
        ("tbill_182d_yield", 6.45),
        ("tbill_364d_yield", 6.52),
        ("gsec_5y_sgl_yield", 6.68),
        ("gsec_10y_sgl_yield", 6.79),
        ("gsec_10y_par_yield", 6.81),
    ):
        _add_obs(sid, date(2026, 11, 27), yv)
    _add_obs("tbill_91d_yield", date(2026, 11, 27), 6.30, scope_override="primary_auction_cutoff")

    # Banking system, monetary aggregates & sectoral credit
    for d_b, dep, dem, tim, cred, nfc in (
        (date(2025, 11, 14), 21000000.0, 2500000.0, 18500000.0, 16800000.0, 16750000.0),
        (date(2026, 11, 13), 23200000.0, 2760000.0, 20440000.0, 18900000.0, 18850000.0),
    ):
        _add_obs("scb_aggregate_deposits", d_b, dep)
        _add_obs("scb_demand_deposits", d_b, dem)
        _add_obs("scb_time_deposits", d_b, tim)
        _add_obs("scb_bank_credit", d_b, cred)
        _add_obs("scb_non_food_credit", d_b, nfc)
        _add_obs("scb_cd_ratio", d_b, round((cred / dep) * 100.0, 2))
        _add_obs("broad_money_m3", d_b, round(dep * 1.15, 1))
        _add_obs("reserve_money_m0", d_b, 4850000.0)
        _add_obs("fx_reserves_total_usd", d_b, 650000.0)
        _add_obs("fx_reserves_fca_usd", d_b, 560000.0)
        _add_obs("fx_reserves_gold_usd", d_b, 68000.0)

    for sid, sval in (
        ("sectoral_gross_bank_credit", 18850000.0),
        ("sectoral_non_food_credit", 18800000.0),
        ("sectoral_agriculture", 2300000.0),
        ("sectoral_industry", 4050000.0),
        ("sectoral_industry_telecom", 132000.0),
        ("sectoral_services", 5200000.0),
        ("sectoral_personal_loans", 6150000.0),
        ("sectoral_personal_housing", 3080000.0),
    ):
        _add_obs(sid, date(2026, 10, 31), sval)

    _add_obs("cpi_combined_index", date(2026, 10, 31), 112.4)
    _add_obs("wpi_all_commodities_index", date(2026, 10, 31), 155.2)
    _add_obs("gdp_real_quarterly", date(2026, 9, 30), 4412000.0)

    # TRAI monthly national & operator metrics (2 adjacent months, market shares sum to 100%)
    for d_t, tot, wir, mob, bb in (
        (date(2026, 9, 30), 1202.0, 1158.0, 1146.0, 962.0),
        (date(2026, 10, 31), 1207.5, 1163.0, 1150.5, 968.0),
    ):
        _add_obs("trai_total_telephone_subs", d_t, tot)
        _add_obs("trai_wireless_subs", d_t, wir)
        _add_obs("trai_mobile_only_subs", d_t, mob)
        _add_obs("trai_broadband_total_subs", d_t, bb)
        _add_obs("trai_active_vlr_pct", d_t, 92.4)

    _add_obs("trai_qpir_gross_revenue", date(2026, 6, 30), 94500.0)
    _add_obs("trai_qpir_agr", date(2026, 6, 30), 79800.0)
    _add_obs("trai_qpir_regulatory_arpu", date(2026, 6, 30), 186.4)

    op_vals = {
        date(2026, 9, 30): [("jio", 478.0, 41.2, 95.8), ("airtel", 392.0, 33.9, 98.4), ("vi", 204.0, 17.6, 86.2), ("bsnl", 82.0, 7.1, 61.0), ("mtnl", 2.0, 0.2, 52.0)],
        date(2026, 10, 31): [("jio", 481.5, 41.4, 96.0), ("airtel", 394.0, 33.9, 98.5), ("vi", 203.0, 17.4, 86.1), ("bsnl", 82.5, 7.1, 61.2), ("mtnl", 2.0, 0.2, 52.0)],
    }
    for d_op, triples in op_vals.items():
        for op_id, s_val, sh_val, vlr_val in triples:
            _add_obs("trai_operator_wireless_subs", d_op, s_val, operator_id=op_id, scope_override="trai_regulatory_mobile")
            _add_obs("trai_operator_market_share", d_op, sh_val, operator_id=op_id, scope_override="trai_regulatory_mobile")
            _add_obs("trai_operator_active_vlr_pct", d_op, vlr_val, operator_id=op_id)

    store.upsert_observations(obs)

    synth_docs = [
        RegulatoryDocumentRecord(
            document_id="synth_doc_mpc_2026_11",
            provider="synthetic_demo",
            institution="Quantour Synthetic Regulatory Demo",
            category="monetary_policy",
            document_type="mpc_resolution",
            title="SYNTHETIC DEMO — Monetary Policy Committee Liquidity & Policy Repo Rate Overview",
            period_id="2026-11",
            publication_date=date(2026, 11, 10),
            source_url="synthetic://quantour/regulatory_demo/doc_mpc",
            page_count=1,
            lifecycle_status="indexed",
            methodology_version="synthetic_demo_v1",
            updated_at_utc=now,
        ),
        RegulatoryDocumentRecord(
            document_id="synth_doc_trai_2026_10",
            provider="synthetic_demo",
            institution="Quantour Synthetic Regulatory Demo",
            category="telecom_regulatory",
            document_type="trai_monthly_release",
            title="SYNTHETIC DEMO — Telecom Subscription Scope & Active VLR Notes",
            period_id="2026-10",
            publication_date=date(2026, 11, 25),
            source_url="synthetic://quantour/regulatory_demo/doc_trai",
            page_count=1,
            lifecycle_status="indexed",
            methodology_version="synthetic_demo_v1",
            updated_at_utc=now,
        ),
    ]
    store.upsert_documents(synth_docs)

    synth_chunks = [
        DocumentChunk(
            chunk_id="synth_reg_chk_1",
            source_id="synth_doc_mpc_2026_11",
            industry_id="regulatory",
            company_id="synthetic_rbi",
            company_name="Quantour Synthetic Regulatory Demo",
            document_title=synth_docs[0].title,
            document_url=synth_docs[0].source_url,
            publisher="Quantour Synthetic Regulatory Demo",
            page_numbers=[1],
            page_start=1,
            page_end=1,
            reporting_period="2026-11",
            publication_date="2026-11-10",
            reporting_scope="synthetic_demo",
            section_heading="SYNTHETIC DEMONSTRATION — Policy Repo Rate & System Liquidity",
            document_type="mpc_resolution",
            chunk_type="narrative",
            extraction_quality_status="good",
            token_count=26,
            char_count=178,
            chunk_index_in_source=0,
            content_hash=hashlib.sha256(b"synth_reg_chk_1").hexdigest(),
            text=(
                "SYNTHETIC DEMONSTRATION DATA (not official RBI filings): Illustrative Policy Repo Rate at 5.25%, "
                "SDF at 5.00%, MSF at 5.50%, and banking system net liquidity surplus context."
            ),
            retrieval_text=(
                "SYNTHETIC DEMONSTRATION DATA Monetary Policy Committee Policy Repo Rate SDF MSF "
                "banking system liquidity WACR TREPS repo spread."
            ),
        ),
        DocumentChunk(
            chunk_id="synth_reg_chk_2",
            source_id="synth_doc_trai_2026_10",
            industry_id="regulatory",
            company_id="synthetic_trai",
            company_name="Quantour Synthetic Regulatory Demo",
            document_title=synth_docs[1].title,
            document_url=synth_docs[1].source_url,
            publisher="Quantour Synthetic Regulatory Demo",
            page_numbers=[1],
            page_start=1,
            page_end=1,
            reporting_period="2026-10",
            publication_date="2026-11-25",
            reporting_scope="synthetic_demo",
            section_heading="SYNTHETIC DEMONSTRATION — TRAI Monthly Subscriber Scope Separation",
            document_type="trai_monthly_release",
            chunk_type="narrative",
            extraction_quality_status="good",
            token_count=24,
            char_count=166,
            chunk_index_in_source=0,
            content_hash=hashlib.sha256(b"synth_reg_chk_2").hexdigest(),
            text=(
                "SYNTHETIC DEMONSTRATION DATA (not official TRAI filings): Mobile-only wireless subscribers, "
                "broadband totals, and active VLR ratios across Jio, Airtel, Vi, and BSNL."
            ),
            retrieval_text=(
                "SYNTHETIC DEMONSTRATION DATA TRAI wireless subscribers mobile-only FWA split "
                "active VLR Jio Airtel Vi BSNL HHI market share."
            ),
        ),
    ]
    build_and_save_index(
        reg_rag_out,
        synth_chunks,
        vectors=None,
        chunking_config=ChunkerConfig(),
        db_path=None,
        embedding_config=EmbeddingConfig(backend="disabled", model_id="disabled", model_version="1.0", device="cpu"),
    )
    return len(obs), len(synth_chunks)


def seed_synthetic_demo_workspace(
    db_path: Path,
    rag_index_dir: Path | None = None,
    *,
    regulatory_db_path: Path | None = None,
    regulatory_rag_dir: Path | None = None,
    overwrite_existing_artifacts: bool = False,
) -> dict[str, int]:
    """Seed synthetic fundamentals and regulatory DuckDB + BM25 RAG assets directly."""
    import tempfile
    from quantour.rag.index_store import build_and_save_index
    from quantour.rag.schemas import ChunkerConfig, EmbeddingConfig

    obs_count, _ = _build_explicit_synthetic_demo_db(db_path)
    rag_chunks_count = 0
    if rag_index_dir is not None and (
        overwrite_existing_artifacts or not (rag_index_dir / "manifest.json").is_file()
    ):
        chunks = _synthetic_demo_chunks(db_path)
        rag_chunks_count = len(chunks)
        build_and_save_index(
            rag_index_dir,
            chunks,
            vectors=None,
            chunking_config=ChunkerConfig(),
            db_path=db_path,
            embedding_config=EmbeddingConfig(
                backend="disabled", model_id="disabled", model_version="1.0", device="cpu"
            ),
        )

    reg_obs_count = 0
    reg_chunks_count = 0
    need_reg_db = regulatory_db_path is not None and (
        overwrite_existing_artifacts or not regulatory_db_path.is_file()
    )
    need_reg_rag = regulatory_rag_dir is not None and (
        overwrite_existing_artifacts or not (regulatory_rag_dir / "manifest.json").is_file()
    )
    if need_reg_db or need_reg_rag:
        with tempfile.TemporaryDirectory() as reg_tmp:
            tmp_dir = Path(reg_tmp)
            tmp_reg_db = regulatory_db_path if need_reg_db else tmp_dir / "regulatory.duckdb"
            tmp_reg_rag = regulatory_rag_dir if need_reg_rag else tmp_dir / "regulatory_index"
            assert tmp_reg_db is not None and tmp_reg_rag is not None
            reg_obs_count, reg_chunks_count = _build_explicit_synthetic_regulatory_bundle(
                tmp_reg_db,
                tmp_reg_rag,
            )

    return {
        "observations": obs_count,
        "rag_chunks": rag_chunks_count,
        "regulatory_observations": reg_obs_count,
        "regulatory_chunks": reg_chunks_count,
    }


def _shared_attached_cols(conn: Any, catalog: str, table: str) -> list[str]:
    """Return ordered column names shared between `main.<table>` and `<catalog>.<table>`."""
    dst_cols = [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')").fetchall()]
    src_cols = {
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_catalog = ? AND table_name = ?",
            [catalog, table],
        ).fetchall()
    }
    return [c for c in dst_cols if c in src_cols]


def _package_regulatory_public_artifacts(
    *,
    policy: DeploymentPolicyLiteral,
    is_synthetic: bool,
    include_synthetic_demo_if_empty: bool,
    source_regulatory_db_path: Path | None,
    source_regulatory_rag_dir: Path | None,
    out_dir: Path,
    exclusion_reasons: dict[str, int],
    optional_artifact_sha256: dict[str, str],
    warnings: list[str],
) -> tuple[int, int, str]:
    """Package Part 3 RBI/TRAI DuckDB + BM25 RAG index or explicit SYNTHETIC_DEMO fallback."""
    import duckdb
    from quantour.regulatory.storage import _SCHEMA_SQL

    reg_db_out = out_dir / PUBLIC_REGULATORY_DB
    if reg_db_out.exists():
        reg_db_out.unlink()
    for sidecar in (Path(f"{reg_db_out}.wal"), Path(f"{reg_db_out}.tmp")):
        if sidecar.exists():
            sidecar.unlink()
    reg_rag_out = out_dir / PUBLIC_REGULATORY_RAG_INDEX
    if reg_rag_out.exists():
        shutil.rmtree(reg_rag_out)

    src_reg_db = Path(source_regulatory_db_path).expanduser().resolve() if source_regulatory_db_path else None
    src_reg_rag = Path(source_regulatory_rag_dir).expanduser().resolve() if source_regulatory_rag_dir else None
    has_real_reg_db = bool(src_reg_db and src_reg_db.is_file())

    if policy == "owner_full_data" and not is_synthetic and has_real_reg_db:
        reg_db_out.parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(str(reg_db_out))
        try:
            conn.execute(_SCHEMA_SQL)
            conn.execute(f"ATTACH '{str(src_reg_db).replace(chr(39), chr(39) * 2)}' AS reg_src (READ_ONLY)")
            try:
                series_cols = _shared_attached_cols(conn, "reg_src", "regulatory_series")
                if series_cols:
                    sc = ", ".join(series_cols)
                    conn.execute(f"INSERT INTO main.regulatory_series ({sc}) SELECT {sc} FROM reg_src.regulatory_series")

                obs_cols = _shared_attached_cols(conn, "reg_src", "regulatory_observations")
                if obs_cols:
                    oc = ", ".join(obs_cols)
                    conn.execute(
                        f"""
                        INSERT INTO main.regulatory_observations ({oc})
                        SELECT {', '.join('o.' + c for c in obs_cols)}
                        FROM reg_src.regulatory_observations o
                        JOIN reg_src.regulatory_series s ON o.series_id = s.series_id
                        WHERE o.validation_status IN ('valid', 'needs_review')
                          AND LOWER(o.source_provider) <> 'yahoo'
                          AND COALESCE(s.deployment_eligible, TRUE) = TRUE
                        """
                    )

                rev_cols = _shared_attached_cols(conn, "reg_src", "regulatory_observation_revisions")
                if rev_cols:
                    rc = ", ".join(rev_cols)
                    conn.execute(
                        f"""
                        INSERT INTO main.regulatory_observation_revisions ({rc})
                        SELECT {', '.join('r.' + c for c in rev_cols)}
                        FROM reg_src.regulatory_observation_revisions r
                        WHERE r.observation_id IN (SELECT observation_id FROM main.regulatory_observations)
                        """
                    )

                ev_cols = _shared_attached_cols(conn, "reg_src", "monetary_policy_events")
                if ev_cols:
                    ec = ", ".join(ev_cols)
                    conn.execute(f"INSERT INTO main.monetary_policy_events ({ec}) SELECT {ec} FROM reg_src.monetary_policy_events")

                doc_cols = _shared_attached_cols(conn, "reg_src", "regulatory_documents")
                if doc_cols:
                    dc = ", ".join(doc_cols)
                    sel_doc = ", ".join("NULL AS local_path" if c == "local_path" else c for c in doc_cols)
                    conn.execute(f"INSERT INTO main.regulatory_documents ({dc}) SELECT {sel_doc} FROM reg_src.regulatory_documents")

                for tbl in ("regulatory_acquisition_cursors", "regulatory_acquisition_runs", "regulatory_quality_events"):
                    tcols = _shared_attached_cols(conn, "reg_src", tbl)
                    if tcols:
                        tc = ", ".join(tcols)
                        conn.execute(f"INSERT INTO main.{tbl} ({tc}) SELECT {tc} FROM reg_src.{tbl}")

                reg_obs_row = conn.execute("SELECT COUNT(*) FROM main.regulatory_observations").fetchone()
                reg_obs_inc = int(reg_obs_row[0]) if reg_obs_row else 0
            finally:
                conn.execute("DETACH reg_src")
        finally:
            conn.close()
        optional_artifact_sha256[PUBLIC_REGULATORY_DB.as_posix()] = public_file_sha256(reg_db_out)

        reg_rag_inc = 0
        if src_reg_rag and (src_reg_rag / "chunks.jsonl").is_file() and (src_reg_rag / "manifest.json").is_file():
            reg_rag_out.mkdir(parents=True, exist_ok=True)
            for fname in ("manifest.json", "chunks.jsonl", "chunk_mapping.json"):
                src_f = src_reg_rag / fname
                if src_f.is_file():
                    dest_f = reg_rag_out / fname
                    shutil.copy2(src_f, dest_f)
                    rel_key = (PUBLIC_REGULATORY_RAG_INDEX / fname).as_posix()
                    optional_artifact_sha256[rel_key] = public_file_sha256(dest_f)
            with (reg_rag_out / "chunks.jsonl").open("r", encoding="utf-8") as handle:
                reg_rag_inc = sum(1 for ln in handle if ln.strip())

        return reg_obs_inc, reg_rag_inc, "owner_full_data"

    if policy == "strict_licensing" and has_real_reg_db:
        try:
            ro = connect_readonly(src_reg_db)
            try:
                cnt_row = ro.execute(
                    "SELECT COUNT(*) FROM regulatory_observations WHERE validation_status IN ('valid', 'needs_review')"
                ).fetchone()
                cnt = int(cnt_row[0]) if cnt_row else 0
            finally:
                ro.close()
            if cnt > 0:
                exclusion_reasons["excluded_regulatory_observations_unresolved_licensing"] = cnt
        except Exception:
            pass
        return 0, 0, "excluded"

    # Clean checkout fallback ONLY when the main bundle itself is explicitly synthetic_demo (`is_synthetic` is True).
    # Never inject synthetic FX or regulatory rates into a bundle serving real company fundamentals.
    if include_synthetic_demo_if_empty and is_synthetic:
        reg_obs_inc, reg_rag_inc = _build_explicit_synthetic_regulatory_bundle(reg_db_out, reg_rag_out)
        optional_artifact_sha256[PUBLIC_REGULATORY_DB.as_posix()] = public_file_sha256(reg_db_out)
        for fname in ("manifest.json", "chunks.jsonl", "chunk_mapping.json"):
            fpath = reg_rag_out / fname
            if fpath.is_file():
                rel_key = (PUBLIC_REGULATORY_RAG_INDEX / fname).as_posix()
                optional_artifact_sha256[rel_key] = public_file_sha256(fpath)
        warnings.append(
            "Local RBI/TRAI cache unavailable during bundle build; packaged explicitly labelled SYNTHETIC_DEMO Part 3 dataset."
        )
        return reg_obs_inc, reg_rag_inc, "synthetic_demo"

    return 0, 0, "absent"


def _package_corporate_public_artifacts(
    *,
    policy: str,
    is_synthetic: bool,
    source_corporate_db_path: Path | None,
    out_dir: Path,
    exclusion_reasons: dict[str, int],
    optional_artifact_sha256: dict[str, str],
) -> tuple[int, str]:
    """Package sanitized Part 2 Corporate DuckDB snapshot strictly under `owner_full_data`."""
    import duckdb
    from quantour.corporate.storage import _SCHEMA_SQL

    corp_db_out = out_dir / PUBLIC_CORPORATE_DB
    if corp_db_out.exists():
        corp_db_out.unlink()
    for sidecar in (Path(f"{corp_db_out}.wal"), Path(f"{corp_db_out}.tmp")):
        if sidecar.exists():
            sidecar.unlink()

    src_corp_db = Path(source_corporate_db_path).expanduser().resolve() if source_corporate_db_path else None
    has_real_corp_db = bool(src_corp_db and src_corp_db.is_file())

    if policy == "owner_full_data" and not is_synthetic and has_real_corp_db:
        corp_db_out.parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(str(corp_db_out))
        try:
            conn.execute(_SCHEMA_SQL)
            conn.execute(f"ATTACH '{str(src_corp_db).replace(chr(39), chr(39) * 2)}' AS corp_src (READ_ONLY)")
            try:
                for tbl in (
                    "corporate_entities",
                    "entity_relationships",
                    "entity_identity_revisions",
                    "corporate_events",
                    "earnings_calendar",
                    "earnings_releases",
                ):
                    cols = _shared_attached_cols(conn, "corp_src", tbl)
                    if cols:
                        cs = ", ".join(cols)
                        conn.execute(f"INSERT INTO main.{tbl} ({cs}) SELECT {cs} FROM corp_src.{tbl}")

                for tbl, prov_col in (
                    ("corporate_announcements", "provider"),
                    ("corporate_actions", "primary_provider"),
                    ("disclosure_acquisition_cursors", "provider"),
                    ("disclosure_acquisition_runs", "provider"),
                    ("corporate_data_quality_events", "provider"),
                ):
                    cols = _shared_attached_cols(conn, "corp_src", tbl)
                    if cols:
                        cs = ", ".join(cols)
                        conn.execute(
                            f"INSERT INTO main.{tbl} ({cs}) SELECT {cs} FROM corp_src.{tbl} "
                            f"WHERE LOWER({prov_col}) NOT LIKE '%yahoo%'"
                        )

                es_cols = _shared_attached_cols(conn, "corp_src", "corporate_event_sources")
                if es_cols:
                    cs = ", ".join(es_cols)
                    conn.execute(
                        f"INSERT INTO main.corporate_event_sources ({cs}) SELECT {cs} FROM corp_src.corporate_event_sources "
                        f"WHERE LOWER(provider) NOT LIKE '%yahoo%'"
                    )

                doc_cols = _shared_attached_cols(conn, "corp_src", "source_documents")
                if doc_cols:
                    dc = ", ".join(doc_cols)
                    sel_doc = ", ".join("NULL AS local_path" if c == "local_path" else c for c in doc_cols)
                    conn.execute(
                        f"INSERT INTO main.source_documents ({dc}) SELECT {sel_doc} FROM corp_src.source_documents "
                        f"WHERE LOWER(provider) NOT LIKE '%yahoo%'"
                    )

                ev_row = conn.execute("SELECT COUNT(*) FROM main.corporate_events").fetchone()
                corp_ev_inc = int(ev_row[0]) if ev_row else 0
            finally:
                conn.execute("DETACH corp_src")
        finally:
            conn.close()
        optional_artifact_sha256[PUBLIC_CORPORATE_DB.as_posix()] = public_file_sha256(corp_db_out)
        return corp_ev_inc, "owner_full_data"

    if policy == "strict_licensing" and has_real_corp_db:
        try:
            ro = connect_readonly(src_corp_db)
            try:
                cnt_row = ro.execute("SELECT COUNT(*) FROM corporate_events").fetchone()
                cnt = int(cnt_row[0]) if cnt_row else 0
            finally:
                ro.close()
            if cnt > 0:
                exclusion_reasons["excluded_corporate_events_unresolved_licensing"] = cnt
        except Exception:
            pass
        return 0, "excluded"

    return 0, "absent"


def build_public_deployment_bundle(
    source_db_path: Path,
    output_dir: Path,
    *,
    source_rag_index_dir: Path | None = Path("data/rag/index"),
    source_processed_dir: Path | None = Path("data/processed"),
    source_raw_dir: Path | None = Path("data/raw"),
    source_reports_dir: Path | None = Path("data/reports"),
    source_eval_dir: Path | None = Path("data/evaluation"),
    source_benchmark_dir: Path | None = Path("tests/data"),
    source_regulatory_db_path: Path | None = Path("data/provider_cache/regulatory_intelligence.duckdb"),
    source_regulatory_rag_dir: Path | None = Path("data/rag/regulatory_index"),
    source_corporate_db_path: Path | None = Path("data/provider_cache/corporate_intelligence.duckdb"),
    web_public_dir: Path | None = Path("web/public"),
    static_overview_out: Path | None = None,
    include_synthetic_demo_if_empty: bool = False,
    fail_if_empty: bool = False,
    deployment_policy: DeploymentPolicyLiteral | str | None = None,
) -> PublicDeploymentBundleResult:
    """Build a complete public deployment bundle across DuckDB, RAG, RBI sheets, reports, eval, and static fallback."""
    policy = resolve_deployment_policy(deployment_policy)
    policy_selected_by = "project_owner" if policy == "owner_full_data" else "strict_licensing_config"
    src_db = Path(source_db_path).expanduser().resolve()
    out_dir = Path(output_dir).expanduser().resolve()
    if out_dir == src_db.parent and out_dir.exists():
        raise ValueError("Refusing to write public deployment bundle into source DB directory directly.")
    out_dir.mkdir(parents=True, exist_ok=True)

    out_db = out_dir / PUBLIC_DB
    db_manifest = out_dir / "public_db_manifest.json"
    snap: PublicSnapshotResult | None = None
    warnings: list[str] = []
    if src_db.exists():
        snap = build_public_snapshot(
            src_db,
            out_db,
            manifest_path=db_manifest,
            fail_if_empty=fail_if_empty and not include_synthetic_demo_if_empty,
            deployment_policy=policy,
        )
        exclusion_reasons = dict(snap.exclusion_reasons)
        if snap.included_rows > 0:
            data_origin = "owner_full_data" if policy == "owner_full_data" else "verified_public"
        else:
            data_origin = "empty"
        is_synthetic = False
        included_obs = snap.included_rows
        excluded_obs = snap.excluded_rows
        total_source_obs = snap.total_source_observations
        strict_eligible_obs = snap.strict_eligible_rows
        unresolved_obs_included = snap.unresolved_licensing_rows_included
        original_licensing_cls = dict(snap.original_licensing_classification)
    else:
        if not include_synthetic_demo_if_empty:
            raise FileNotFoundError(f"Source database does not exist: {src_db}")
        exclusion_reasons = {"source_db_absent": 0}
        data_origin = "empty"
        is_synthetic = False
        included_obs = 0
        excluded_obs = 0
        total_source_obs = 0
        strict_eligible_obs = 0
        unresolved_obs_included = 0
        original_licensing_cls = {}

    if included_obs == 0:
        if include_synthetic_demo_if_empty:
            included_obs, _ = _build_explicit_synthetic_demo_db(out_db)
            data_origin = "synthetic_demo"
            is_synthetic = True
            strict_eligible_obs = 0
            unresolved_obs_included = 0
            db_manifest.write_text(
                json.dumps(
                    {
                        "source_db_path": str(src_db),
                        "output_db_path": str(out_db),
                        "deployment_policy": policy,
                        "policy_selected_by": policy_selected_by,
                        "total_source_observations": total_source_obs,
                        "included_rows": included_obs,
                        "excluded_rows": excluded_obs,
                        "data_origin": "synthetic_demo",
                        "is_synthetic_demo": True,
                        "exclusion_reasons": exclusion_reasons,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            warnings.append(
                "No financial observations qualified for real-data bundle; "
                "built explicitly labelled SYNTHETIC_DEMO dataset instead."
            )
        elif fail_if_empty:
            raise PermissionError(
                f"Fail-closed public bundle aborted ({policy}): 0 of {total_source_obs} observations are eligible for public deployment."
            )

    # Read eligible source_ids cleanly from the finalized public/demo DB
    eligible_source_ids: set[str] = set()
    pcon = connect_readonly(out_db)
    try:
        eligible_source_ids = {str(r[0]) for r in pcon.execute("SELECT source_id FROM sources").fetchall()}
        obs_cnt_row = pcon.execute("SELECT COUNT(*) FROM observations").fetchone()
        final_obs_count = int(obs_cnt_row[0]) if obs_cnt_row else 0
        from quantour.api.dependencies import compute_dataset_version
        with QuantourDatabase(out_db, read_only=True) as ro_wrap:
            dataset_version = compute_dataset_version(ro_wrap, out_db)
    finally:
        pcon.close()

    optional_artifact_sha256: dict[str, str] = {}

    # 1. Static CSV/JSON exports audit & filtering (not packaged into bundle runtime)
    static_exports_inc = 0
    static_exports_exc = 0
    if source_processed_dir and Path(source_processed_dir).exists():
        for csv_path in sorted(Path(source_processed_dir).glob("*.csv")):
            static_exports_exc += 1
            reason = f"excluded_derived_export:{csv_path.name}"
            exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

    # 1b. RBI Scheduled Commercial Bank spreadsheets (~123 KB; needed by banking macro overview & insights)
    rbi_workbooks_inc = 0
    raw_out = out_dir / PUBLIC_RAW_DIR
    rbi_out = raw_out / "banking" / "rbi"
    if rbi_out.exists():
        shutil.rmtree(rbi_out)
    if policy == "owner_full_data" and not is_synthetic and source_raw_dir:
        rbi_src = Path(source_raw_dir) / "banking" / "rbi"
        if rbi_src.is_dir():
            rbi_out.mkdir(parents=True, exist_ok=True)
            for xlsx in sorted(rbi_src.glob("*.xlsx")):
                if xlsx.is_file():
                    dest = rbi_out / xlsx.name
                    shutil.copy2(xlsx, dest)
                    rbi_workbooks_inc += 1
                    rel_key = (PUBLIC_RAW_DIR / "banking" / "rbi" / xlsx.name).as_posix()
                    optional_artifact_sha256[rel_key] = public_file_sha256(dest)

    # 2. RAG passages & lightweight BM25-only public index
    from quantour.rag.index_store import build_and_save_index
    from quantour.rag.schemas import ChunkerConfig, DocumentChunk, EmbeddingConfig

    rag_exc = 0
    eligible_chunks = _synthetic_demo_chunks(out_db) if is_synthetic else []
    source_inaccessible: list[str] = []
    source_chunking: dict[str, Any] | ChunkerConfig = ChunkerConfig()
    if source_rag_index_dir and not is_synthetic:
        src_manifest_path = Path(source_rag_index_dir) / "manifest.json"
        if src_manifest_path.exists():
            try:
                src_manifest_data = json.loads(src_manifest_path.read_text(encoding="utf-8"))
                if isinstance(src_manifest_data, dict):
                    source_inaccessible = [
                        str(sid)
                        for sid in (src_manifest_data.get("inaccessible_sources") or [])
                        if str(sid) in eligible_source_ids
                    ]
                    if isinstance(src_manifest_data.get("chunking_config"), dict):
                        source_chunking = src_manifest_data["chunking_config"]
            except Exception:
                pass
    if source_rag_index_dir and (Path(source_rag_index_dir) / "chunks.jsonl").exists():
        with (Path(source_rag_index_dir) / "chunks.jsonl").open("r", encoding="utf-8") as handle:
            for line in handle:
                raw = line.strip()
                if not raw:
                    continue
                ch = DocumentChunk.model_validate_json(raw)
                if not is_synthetic and ch.source_id in eligible_source_ids:
                    eligible_chunks.append(ch)
                else:
                    rag_exc += 1
    rag_inc = len(eligible_chunks)
    if rag_exc:
        exclusion_reasons["excluded_unverified_rag_passages"] = rag_exc
    build_and_save_index(
        out_dir / PUBLIC_RAG_INDEX,
        eligible_chunks,
        vectors=None,
        chunking_config=source_chunking,
        inaccessible_sources=source_inaccessible,
        db_path=out_db,
        embedding_config=EmbeddingConfig(
            backend="disabled", model_id="disabled", model_version="1.0", device="cpu"
        ),
    )

    # 2b. Part 3 Regulatory & Macroeconomic Intelligence packaging (owner_full_data real data or explicit SYNTHETIC_DEMO fallback)
    reg_obs_inc, reg_rag_inc, reg_origin = _package_regulatory_public_artifacts(
        policy=policy,
        is_synthetic=is_synthetic,
        include_synthetic_demo_if_empty=include_synthetic_demo_if_empty,
        source_regulatory_db_path=source_regulatory_db_path,
        source_regulatory_rag_dir=source_regulatory_rag_dir,
        out_dir=out_dir,
        exclusion_reasons=exclusion_reasons,
        optional_artifact_sha256=optional_artifact_sha256,
        warnings=warnings,
    )

    # 2c. Part 2 Corporate Disclosures DuckDB packaging (owner_full_data real data only; corporate RAG index stays local)
    corp_ev_inc, corp_origin = _package_corporate_public_artifacts(
        policy=policy,
        is_synthetic=is_synthetic,
        source_corporate_db_path=source_corporate_db_path,
        out_dir=out_dir,
        exclusion_reasons=exclusion_reasons,
        optional_artifact_sha256=optional_artifact_sha256,
    )

    # 3. Research reports packaging
    reports_inc = 0
    reports_exc = 0
    reports_out = out_dir / PUBLIC_REPORTS_DIR
    if reports_out.exists():
        shutil.rmtree(reports_out)
    reports_out.mkdir(parents=True, exist_ok=True)
    if source_reports_dir and Path(source_reports_dir).exists():
        for rfile in sorted(Path(source_reports_dir).rglob("*")):
            if rfile.is_dir():
                continue
            if policy == "owner_full_data" and not is_synthetic and rfile.suffix.lower() == ".json":
                dest = reports_out / rfile.name
                shutil.copy2(rfile, dest)
                reports_inc += 1
                rel_key = (PUBLIC_REPORTS_DIR / rfile.name).as_posix()
                optional_artifact_sha256[rel_key] = public_file_sha256(dest)
            else:
                reports_exc += 1
                reason = f"excluded_derived_report_artifact:{rfile.suffix.lstrip('.') or 'file'}"
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

    # 4. Evaluation Lab scorecards and benchmark metadata
    eval_inc = 0
    eval_exc = 0
    eval_out = out_dir / PUBLIC_EVALUATION_DIR
    if eval_out.exists():
        shutil.rmtree(eval_out)
    if policy == "owner_full_data" and not is_synthetic:
        eval_files: list[Path] = []
        if source_eval_dir and Path(source_eval_dir).is_dir():
            eval_files.extend(
                sorted(
                    p for p in Path(source_eval_dir).glob("*.json")
                    if p.is_file()
                )
            )
        if source_benchmark_dir and Path(source_benchmark_dir).is_dir():
            for bench_name in ("golden_benchmark_v1.json", "banking_benchmark_v1.json"):
                bp = Path(source_benchmark_dir) / bench_name
                if bp.is_file():
                    eval_files.append(bp)
        if eval_files:
            eval_out.mkdir(parents=True, exist_ok=True)
            for efile in eval_files:
                dest = eval_out / efile.name
                shutil.copy2(efile, dest)
                eval_inc += 1
                rel_key = (PUBLIC_EVALUATION_DIR / efile.name).as_posix()
                optional_artifact_sha256[rel_key] = public_file_sha256(dest)
    else:
        eval_exc = sum(1 for path in Path(source_eval_dir).glob("*.json") if path.is_file()) if source_eval_dir else 0
        if eval_exc:
            exclusion_reasons["excluded_local_evaluation_artifact"] = eval_exc

    # 5. Frontend public asset hygiene check
    fe_audited = 0
    fe_flagged = 0
    disallowed_ext = {".db", ".duckdb", ".csv", ".parquet", ".xlsx", ".xml", ".pdf"}
    if web_public_dir and Path(web_public_dir).exists():
        for asset in sorted(Path(web_public_dir).rglob("*")):
            if asset.is_dir():
                continue
            fe_audited += 1
            if asset.suffix.lower() in disallowed_ext or (
                asset.suffix.lower() == ".json" and "static_overview" not in asset.name
            ):
                fe_flagged += 1
                reason = f"flagged_web_public_asset:{asset.name}"
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

    # 6. Pre-generated static landing fallback JSON strictly from public/demo DB
    generated_at = datetime.now(timezone.utc).isoformat()
    bundle_overview = out_dir / PUBLIC_OVERVIEWS
    static_out = Path(static_overview_out).expanduser().resolve() if static_overview_out else bundle_overview
    static_out.parent.mkdir(parents=True, exist_ok=True)
    static_payload: dict[str, Any] = {
        "snapshot_version": "phase11-static-v2",
        "generated_at": generated_at,
        "dataset_version": dataset_version,
        "deployment_policy": policy,
        "policy_selected_by": policy_selected_by,
        "data_origin": data_origin,
        "is_synthetic_demo": is_synthetic,
        "synthetic_demo_warning": (
            "SYNTHETIC DEMONSTRATION DATA — NOT ACTUAL REPORTED COMPANY RESULTS."
            if is_synthetic
            else None
        ),
        "dataset_meta": None,
        "industries": None,
        "periods": {},
        "telecom_overview": None,
        "banking_overview": None,
    }
    overviews_by_period: dict[str, dict[str, Any]] = {}
    insights_by_industry: dict[str, list[dict[str, Any]]] = {}
    quality_by_industry: dict[str, dict[str, Any]] = {}
    report_presets: list[dict[str, Any]] = []
    use_full_local_sources = (policy == "owner_full_data" and not is_synthetic)
    if final_obs_count > 0:
        from quantour.api.config import ApiSettings
        from quantour.api.routers.analytics import get_banking_overview, get_market_overview
        from quantour.api.routers.catalog import list_industries, list_industry_periods
        from quantour.api.routers.intelligence import get_insight_models
        from quantour.api.routers.quality import get_quality_overview
        from quantour.api.routers.system import get_dataset_metadata

        pub_settings = ApiSettings(
            db_path=out_db,
            environment="production",
            deployment_mode="public",
            deployment_policy=policy,
            public_snapshot_manifest_path=None,
            raw_dir=raw_out if use_full_local_sources else out_dir / "_public_no_raw",
            reports_dir=reports_out,
            evaluation_results_path=eval_out / "phase7_benchmark_results.json",
            evaluation_benchmark_path=eval_out / "golden_benchmark_v1.json",
            rag_retrieval_mode="bm25_only",
            reports_allow_disk_save=False,
        )
        with QuantourDatabase(out_db, read_only=True, allow_local_sources=use_full_local_sources) as pub_ro:
            static_payload["dataset_meta"] = get_dataset_metadata(
                settings=pub_settings, db=pub_ro
            ).model_dump(mode="json")
            ind_resp = list_industries(db=pub_ro)
            static_payload["industries"] = ind_resp.model_dump(mode="json")

            periods_map: dict[str, Any] = {}
            for ind_id in ("telecom", "banking"):
                try:
                    periods_map[ind_id] = list_industry_periods(
                        industry_id=ind_id, db=pub_ro
                    ).model_dump(mode="json")
                except Exception:
                    continue
            static_payload["periods"] = periods_map

            latest_periods: dict[str, str] = {}
            for industry, overview, scope in (
                ("telecom", get_market_overview, "india_operator_reported"),
                ("banking", get_banking_overview, "banking_standalone"),
            ):
                if is_synthetic or use_full_local_sources:
                    period_rows = pub_ro.conn.execute(
                        """
                        SELECT DISTINCT o.period_id, COALESCE(p.period_start_date, '9999-12-31') AS sort_dt
                        FROM observations o
                        LEFT JOIN reporting_periods p ON o.period_id = p.period_id
                        WHERE o.industry_id = ?
                        ORDER BY sort_dt ASC, o.period_id ASC
                        """,
                        [industry],
                    ).fetchall()
                    periods = [row[0] for row in period_rows]
                else:
                    periods = [None]
                industry_overviews = {}
                for period_id in periods:
                    try:
                        result = overview(
                            industry_id=industry, period_id=period_id, scope_group=scope, settings=pub_settings, db=pub_ro
                        )
                    except Exception as exc:
                        if is_synthetic:
                            raise
                        warnings.append(f"Skipped static {industry} overview preview: {exc}")
                        continue
                    industry_overviews[result.period_id] = result.model_dump(mode="json")
                    latest_periods[industry] = result.period_id
                overviews_by_period[industry] = industry_overviews
                static_payload[f"{industry}_overview"] = industry_overviews.get(latest_periods.get(industry))
                if industry_overviews:
                    insights_by_industry[industry] = [
                        item.model_dump(mode="json") for item in get_insight_models(industry, pub_settings, pub_ro)
                    ]
                    quality_by_industry[industry] = get_quality_overview(
                        industry_id=industry, only_gaps=False, settings=pub_settings, db=pub_ro,
                    ).model_dump(mode="json")
            if is_synthetic:
                report_presets = _build_synthetic_report_presets(pub_ro, out_dir, latest_periods)
    if static_out != bundle_overview:
        static_out.write_text(json.dumps(static_payload, indent=2), encoding="utf-8")
    static_payload["overview_by_period"] = overviews_by_period
    static_payload["insights_by_industry"] = insights_by_industry
    static_payload["quality_by_industry"] = quality_by_industry
    bundle_overview.write_text(json.dumps(static_payload, separators=(",", ":")), encoding="utf-8")
    (out_dir / PUBLIC_REPORTS).write_text(json.dumps(report_presets, separators=(",", ":")), encoding="utf-8")

    bundle_man = out_dir / "deployment_manifest.json"
    result = PublicDeploymentBundleResult(
        bundle_dir=str(out_dir),
        output_db_path=str(out_db),
        manifest_path=str(bundle_man),
        static_overview_path=str(static_out),
        dataset_version=dataset_version,
        generated_at=generated_at,
        data_origin=data_origin,
        is_synthetic_demo=is_synthetic,
        source_observations_total=total_source_obs,
        included_observations=included_obs,
        excluded_observations=excluded_obs,
        rag_chunks_included=rag_inc,
        rag_chunks_excluded=rag_exc,
        static_exports_included=static_exports_inc,
        static_exports_excluded=static_exports_exc,
        reports_included=reports_inc if (policy == "owner_full_data" and not is_synthetic) else len(report_presets),
        reports_excluded=reports_exc,
        evaluation_included=eval_inc,
        evaluation_excluded=eval_exc,
        frontend_assets_audited=fe_audited,
        frontend_assets_flagged=fe_flagged,
        exclusion_reasons=exclusion_reasons,
        warnings=tuple(warnings),
        deployment_policy=policy,
        policy_selected_by=policy_selected_by,
        rbi_workbooks_included=rbi_workbooks_inc,
        strict_eligible_observations=strict_eligible_obs,
        unresolved_licensing_observations_included=unresolved_obs_included,
        regulatory_observations_included=reg_obs_inc,
        regulatory_rag_chunks_included=reg_rag_inc,
        regulatory_data_origin=reg_origin,
        is_synthetic_regulatory=(reg_origin == "synthetic_demo"),
        corporate_events_included=corp_ev_inc,
        corporate_data_origin=corp_origin,
    )
    if policy == "owner_full_data" and not is_synthetic:
        source_eligibility_summary: dict[str, Any] = {
            "deployment_policy": policy,
            "policy_selected_by": policy_selected_by,
            "licensing_review_status": "handled_separately_by_project_owner",
            "strict_eligible_observations": strict_eligible_obs,
            "unresolved_licensing_observations_included": unresolved_obs_included,
            "original_licensing_classification": original_licensing_cls,
            "yahoo_finance": "excluded_unofficial_restricted",
            "synthetic_demo": "not_used",
        }
    else:
        source_eligibility_summary = {
            "deployment_policy": policy,
            "policy_selected_by": policy_selected_by,
            "sec_edgar": "eligible_public_domain",
            "synthetic_demo": "eligible_if_explicitly_labelled" if is_synthetic else "not_used",
            "nse_xbrl": "excluded_exchange_restricted",
            "yahoo_finance": "excluded_unofficial_restricted",
            "rbi_and_ir_pdfs": "excluded_unresolved_derived_rights",
        }
    bundle_man.write_text(
        json.dumps(
            {
                **result.__dict__,
                "artifact_sha256": {
                    rel.as_posix(): public_file_sha256(out_dir / rel) for rel in PUBLIC_BUNDLE_FILES
                },
                "optional_artifact_sha256": optional_artifact_sha256,
                "source_eligibility": source_eligibility_summary,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return result
