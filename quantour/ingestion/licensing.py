"""Data licensing classification, fail-closed public snapshot builder, and repository audit."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping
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
    PUBLIC_DB,
    PUBLIC_OVERVIEWS,
    PUBLIC_REPORTS,
    PUBLIC_RAG_INDEX,
    PUBLIC_RAG_PROCESSED,
    public_file_sha256,
)

if TYPE_CHECKING:
    from quantour.rag.schemas import DocumentChunk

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

    conn = connect_readonly(src_path)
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
        if not isinstance(payload, dict) or payload.get("is_synthetic_demo") is not True or payload.get("data_origin") != "synthetic_demo":
            findings.append(
                AuditFinding(
                    artifact_path=s_rel,
                    category="frontend_static_data",
                    license_status="restricted_unresolved",
                    finding="Frontend static fallback JSON must be strictly flagged is_synthetic_demo=true and data_origin='synthetic_demo'.",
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
    data_origin: str  # verified_public | synthetic_demo | empty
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


def build_public_deployment_bundle(
    source_db_path: Path,
    output_dir: Path,
    *,
    source_rag_index_dir: Path | None = Path("data/rag/index"),
    source_processed_dir: Path | None = Path("data/processed"),
    source_reports_dir: Path | None = Path("data/reports"),
    source_eval_dir: Path | None = Path("data/evaluation"),
    web_public_dir: Path | None = Path("web/public"),
    static_overview_out: Path | None = None,
    include_synthetic_demo_if_empty: bool = False,
    fail_if_empty: bool = False,
) -> PublicDeploymentBundleResult:
    """Build a complete, audited public deployment bundle across DuckDB, RAG, reports, eval, and frontend assets."""
    src_db = Path(source_db_path).expanduser().resolve()
    out_dir = Path(output_dir).expanduser().resolve()
    if out_dir == src_db.parent and out_dir.exists():
        raise ValueError("Refusing to write public deployment bundle into source DB directory directly.")
    out_dir.mkdir(parents=True, exist_ok=True)

    out_db = out_dir / PUBLIC_DB
    db_manifest = out_dir / "public_db_manifest.json"
    snap: PublicSnapshotReport | None = None
    warnings: list[str] = []
    if src_db.exists():
        snap = build_public_snapshot(
            src_db,
            out_db,
            manifest_path=db_manifest,
            fail_if_empty=fail_if_empty and not include_synthetic_demo_if_empty,
        )
        exclusion_reasons = dict(snap.exclusion_reasons)
        data_origin = "verified_public" if snap.included_rows > 0 else "empty"
        is_synthetic = False
        included_obs = snap.included_rows
        excluded_obs = snap.excluded_rows
        total_source_obs = snap.total_source_observations
    else:
        if not include_synthetic_demo_if_empty:
            raise FileNotFoundError(f"Source database does not exist: {src_db}")
        exclusion_reasons = {"source_db_absent": 0}
        data_origin = "empty"
        is_synthetic = False
        included_obs = 0
        excluded_obs = 0
        total_source_obs = 0

    if included_obs == 0:
        if include_synthetic_demo_if_empty:
            included_obs, _ = _build_explicit_synthetic_demo_db(out_db)
            data_origin = "synthetic_demo"
            is_synthetic = True
            db_manifest.write_text(
                json.dumps(
                    {
                        "source_db_path": str(src_db),
                        "output_db_path": str(out_db),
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
                "No third-party redistribution-cleared financial observations were present in source DB; "
                "built explicitly labelled SYNTHETIC_DEMO dataset instead of exposing restricted records."
            )
        elif fail_if_empty:
            raise PermissionError(
                f"Fail-closed public bundle aborted: 0 of {total_source_obs} observations are eligible for public redistribution."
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

    # 1. Static CSV/JSON exports audit & filtering
    static_exports_inc = 0
    static_exports_exc = 0
    if source_processed_dir and Path(source_processed_dir).exists():
        for csv_path in sorted(Path(source_processed_dir).glob("*.csv")):
            static_exports_exc += 1
            reason = f"excluded_derived_export:{csv_path.name}"
            exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

    # 2. RAG passages & lightweight BM25-only public index
    from quantour.rag.index_store import build_and_save_index
    from quantour.rag.schemas import ChunkerConfig, DocumentChunk, EmbeddingConfig

    rag_exc = 0
    eligible_chunks = _synthetic_demo_chunks(out_db) if is_synthetic else []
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
        db_path=out_db,
        embedding_config=EmbeddingConfig(
            backend="disabled", model_id="disabled", model_version="1.0", device="cpu"
        ),
        chunking_config=ChunkerConfig(),
    )

    # 3. Research reports filtering (exclude reports referencing non-eligible sources)
    reports_exc = 0
    reports_out = out_dir / "reports"
    reports_out.mkdir(parents=True, exist_ok=True)
    if source_reports_dir and Path(source_reports_dir).exists():
        for rfile in sorted(Path(source_reports_dir).rglob("*")):
            if rfile.is_dir():
                continue
            reports_exc += 1
            reason = f"excluded_derived_report_artifact:{rfile.suffix.lstrip('.') or 'file'}"
            exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1

    # Local evaluations can contain nested source passages and results for a different warehouse.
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
    report_presets: list[dict[str, Any]] = []
    if final_obs_count > 0:
        from quantour.api.config import ApiSettings
        from quantour.api.routers.analytics import get_banking_overview, get_market_overview
        from quantour.api.routers.catalog import list_industries, list_industry_periods
        from quantour.api.routers.system import get_dataset_metadata

        pub_settings = ApiSettings(
            db_path=out_db,
            environment="production",
            deployment_mode="public",
            public_snapshot_manifest_path=None,
            rag_retrieval_mode="bm25_only",
            reports_allow_disk_save=False,
        )
        with QuantourDatabase(out_db, read_only=True, allow_local_sources=False) as pub_ro:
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
                if is_synthetic:
                    period_rows = pub_ro.conn.execute(
                        "SELECT DISTINCT period_id FROM observations WHERE industry_id = ? ORDER BY period_id",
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
            if is_synthetic:
                report_presets = _build_synthetic_report_presets(pub_ro, out_dir, latest_periods)
    if static_out != bundle_overview:
        static_out.write_text(json.dumps(static_payload, indent=2), encoding="utf-8")
    static_payload["overview_by_period"] = overviews_by_period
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
        reports_included=len(report_presets),
        reports_excluded=reports_exc,
        evaluation_included=0,
        evaluation_excluded=eval_exc,
        frontend_assets_audited=fe_audited,
        frontend_assets_flagged=fe_flagged,
        exclusion_reasons=exclusion_reasons,
        warnings=tuple(warnings),
    )
    bundle_man.write_text(
        json.dumps(
            {
                **result.__dict__,
                "artifact_sha256": {
                    rel.as_posix(): public_file_sha256(out_dir / rel) for rel in PUBLIC_BUNDLE_FILES
                },
                "source_eligibility": {
                    "sec_edgar": "eligible_public_domain",
                    "synthetic_demo": "eligible_if_explicitly_labelled" if is_synthetic else "not_used",
                    "nse_xbrl": "excluded_exchange_restricted",
                    "yahoo_finance": "excluded_unofficial_restricted",
                    "rbi_and_ir_pdfs": "excluded_unresolved_derived_rights",
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return result
