"""Data licensing classification, fail-closed public snapshot builder, and repository audit."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import duckdb

from quantour.core.database import QuantourDatabase
from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)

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
    """Fail-closed public snapshot build report with row-level lineage accounting."""

    source_db_path: str
    output_db_path: str
    manifest_path: str
    total_source_observations: int
    included_rows: int
    excluded_rows: int
    deployment_ready: bool
    exclusion_reasons: dict[str, int]
    included_source_types: dict[str, int]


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
) -> tuple[bool, str]:
    """Verify whether a staged observation may be promoted to analytical/public storage."""
    norm = provider.strip().lower()
    if norm in {"yahoo", "yfinance"}:
        return False, "LICENSE_BLOCKED: yfinance / Yahoo Finance data is prohibited from warehouse promotion and public deployment."
    if validation_status != "valid":
        return False, f"VALIDATION_BLOCKED: observation has validation_status={validation_status!r}."
    if review_status != "verified":
        return False, f"REVIEW_BLOCKED: observation has review_status={review_status!r} (must be 'verified')."
    dec = classify_source_license(norm, provider_restricted=restricted)
    if dec.restricted or not dec.redistribution_verified:
        return False, f"LICENSE_BLOCKED: provider={norm!r} lacks verified public redistribution permission ({dec.license_class})."
    return True, "Eligible for controlled warehouse promotion."


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SEC_ARCHIVE_PATH_RE = re.compile(r"^/Archives/edgar/data/\d+/.+")
_SEC_API_PATH_RE = re.compile(r"^/api/xbrl/(companyfacts/CIK\d{10}\.json|companyconcept/CIK\d{10}/[^/]+/[^/]+\.json)$")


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


def evaluate_row_redistribution_eligibility(row: Mapping[str, Any]) -> tuple[bool, str]:
    """Fail-closed row-level eligibility check using source lineage and extraction method."""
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

    # Fail closed on all other public URLs (IR PDFs, RBI workbooks, TRAI PDFs, manual CSVs):
    # public downloadability does not grant third-party redistribution permission.
    if source_type == "edgar_filing" and (urlsplit(url).hostname or "").lower() in SEC_EDGAR_VERIFIED_HOSTS:
        return False, "excluded_non_filing_sec_url"
    return False, f"excluded_unverified_redistribution_rights:{source_type or 'unknown'}"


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
) -> PublicSnapshotResult:
    """Build a fail-closed public DuckDB snapshot retaining ONLY rows with verified redistribution rights."""
    src_path = Path(source_db_path).expanduser()
    out_path = Path(output_db_path).expanduser()
    man_path = Path(manifest_path).expanduser() if manifest_path else out_path.with_name(f"{out_path.stem}_manifest.json")
    _validate_snapshot_paths(src_path, out_path, man_path)

    conn = duckdb.connect(str(src_path), read_only=True)
    try:
        tables = {r[0] for r in conn.execute("SHOW TABLES").fetchall()}
        has_entity_periods = "entity_fiscal_periods" in tables
        has_context = "ingestion_observation_context" in tables

        obs_df = conn.execute(
            """
            SELECT o.*, s.source_type, s.document_url, s.sha256_checksum
            FROM observations o
            LEFT JOIN sources s ON o.source_id = s.source_id
            ORDER BY o.observation_id
            """
        ).df()

        included_rows_data: list[dict[str, Any]] = []
        exclusion_reasons: dict[str, int] = {}
        included_source_types: dict[str, int] = {}

        for record in obs_df.to_dict(orient="records"):
            eligible, reason = evaluate_row_redistribution_eligibility(record)
            if eligible:
                included_rows_data.append(record)
                stype = str(record.get("source_type") or "unknown")
                included_source_types[stype] = included_source_types.get(stype, 0) + 1
            else:
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

        if fail_if_empty and not included_rows_data:
            raise PermissionError(
                f"Fail-closed public snapshot aborted: 0 of {len(obs_df)} observations have verified redistribution rights "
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
        context_raw = (
            conn.execute("SELECT * FROM ingestion_observation_context").fetchall()
            if has_context
            else []
        )
        context_cols = [d[0] for d in conn.execute("SELECT * FROM ingestion_observation_context LIMIT 0").description] if has_context else []
    finally:
        conn.close()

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
                        "total_source_observations": result.total_source_observations,
                        "included_rows": result.included_rows,
                        "excluded_rows": result.excluded_rows,
                        "deployment_ready": result.deployment_ready,
                        "included_source_types": result.included_source_types,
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
        if p.startswith(("data/processed/", "data/reports/"))
        or (p.startswith("web/public/") and Path(p).suffix.lower() in {".db", ".duckdb", ".csv", ".json", ".parquet", ".xlsx", ".xml"})
    ]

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
