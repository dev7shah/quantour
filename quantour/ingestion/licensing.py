"""Data licensing classification, deployment gating, and repository redistribution audit."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LicenseDecision:
    """Policy decision for a provider/source batch or staged observation."""

    provider: str
    license_class: str
    restricted: bool
    deployment_eligible: bool
    reason: str


@dataclass(frozen=True)
class AuditFinding:
    """Tracked repository artifact redistribution finding."""

    artifact_path: str
    category: str
    license_status: str  # verified_public | restricted_unresolved | derived_review_needed | ignored_cache
    finding: str


@dataclass(frozen=True)
class LicensingAuditReport:
    """Structured audit summary of tracked artifacts and cached data."""

    total_tracked_data_files: int
    yahoo_tracked_count: int
    nse_tracked_xbrl_count: int
    rbi_tracked_xlsx_count: int
    cache_ignored_in_git: bool
    unresolved_rights_count: int
    findings: tuple[AuditFinding, ...]


_PROVIDER_LICENSING: dict[str, LicenseDecision] = {
    "edgar": LicenseDecision(
        provider="edgar",
        license_class="public_statutory",
        restricted=False,
        deployment_eligible=True,
        reason="SEC EDGAR filings are public statutory US federal disclosures (redistributable with attribution).",
    ),
    "rbi": LicenseDecision(
        provider="rbi",
        license_class="regulator_public",
        restricted=False,
        deployment_eligible=True,
        reason="Reserve Bank of India statistical publications permit non-commercial citation/attribution.",
    ),
    "issuer_ir": LicenseDecision(
        provider="issuer_ir",
        license_class="issuer_disclosure",
        restricted=False,
        deployment_eligible=True,
        reason="Official company investor relations results releases and presentations.",
    ),
    "nse": LicenseDecision(
        provider="nse",
        license_class="exchange_restricted",
        restricted=True,
        deployment_eligible=False,
        reason="NSE Archives XBRL carries exchange terms restricting unauthorized commercial redistribution.",
    ),
    "yahoo": LicenseDecision(
        provider="yahoo",
        license_class="unofficial_restricted",
        restricted=True,
        deployment_eligible=False,
        reason="yfinance / Yahoo Finance is personal research-only and strictly excluded from public deployment.",
    ),
}


def classify_source_license(provider: str, *, provider_restricted: bool | None = None) -> LicenseDecision:
    """Return licensing policy for a provider, honoring explicit `restricted=True` flags."""
    norm = provider.strip().lower()
    base = _PROVIDER_LICENSING.get(
        norm,
        LicenseDecision(
            provider=norm,
            license_class="unverified_external",
            restricted=True,
            deployment_eligible=False,
            reason=f"Provider {norm!r} lacks explicit redistribution verification.",
        ),
    )
    if provider_restricted is True and base.deployment_eligible:
        return LicenseDecision(
            provider=norm,
            license_class=base.license_class,
            restricted=True,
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
    if classify_source_license(norm, provider_restricted=restricted).restricted:
        return False, f"LICENSE_BLOCKED: provider={norm!r} is restricted to local staging."
    return True, "Eligible for controlled warehouse promotion."


def audit_repository_licensing(repo_root: Path | None = None) -> LicensingAuditReport:
    """Inventory tracked storage and served data paths without asserting rights from filenames."""
    root = Path(repo_root) if repo_root else Path.cwd()
    tracked_raw = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "data/", "web/public/"],
        text=True,
    ).rstrip("\0").split("\0")
    tracked_raw = [path for path in tracked_raw if path]

    findings: list[AuditFinding] = []
    yahoo_tracked = [p for p in tracked_raw if "yahoo" in p.lower() or "yfinance" in p.lower()]
    nse_xmls = [p for p in tracked_raw if p.startswith("data/raw/banking/xbrl/") and p.endswith(".xml")]
    rbi_xlsxs = [p for p in tracked_raw if p.startswith("data/raw/banking/rbi/") and p.endswith(".xlsx")]
    processed_or_reports = [
        p for p in tracked_raw if p.startswith(("data/processed/", "data/reports/"))
        or (p.startswith("web/public/") and Path(p).suffix.lower() in {".db", ".duckdb", ".csv", ".json", ".parquet", ".xlsx", ".xml"})
    ]

    tracked_cache = [p for p in tracked_raw if p.startswith("data/provider_cache/")]
    if tracked_cache:
        findings.append(AuditFinding(
            artifact_path=f"data/provider_cache/ ({len(tracked_cache)} tracked files)",
            category="tracked_provider_cache",
            license_status="restricted_unresolved",
            finding="The provider cache can contain restricted payloads and must stay local.",
        ))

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
                artifact_path=f"data/raw/banking/xbrl/*.xml ({len(nse_xmls)} files)",
                category="exchange_xbrl_mirror",
                license_status="restricted_unresolved",
                finding=(
                    "UNRESOLVED REDISTRIBUTION RIGHTS: NSE corporate XBRL filings (nsearchives.nseindia.in) "
                    "are tracked in git; NSE Website Terms prohibit unauthorized public/commercial redistribution. "
                    "Verify license or move raw XML mirrors to git-ignored cache before public release."
                ),
            )
        )

    if rbi_xlsxs:
        findings.append(
            AuditFinding(
                artifact_path=f"data/raw/banking/rbi/*.xlsx ({len(rbi_xlsxs)} files)",
                category="central_bank_statistics",
                license_status="derived_review_needed",
                finding="RBI statistical workbooks found. Confirm applicable reuse terms for the planned distribution.",
            )
        )

    if processed_or_reports:
        findings.append(
            AuditFinding(
                artifact_path=f"Tracked analytical outputs and public data assets ({len(processed_or_reports)} files)",
                category="derived_analytical_artifacts",
                license_status="derived_review_needed",
                finding=(
                    "File inventory alone cannot establish row-level provenance or reuse rights. "
                    "Review these outputs before public deployment."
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

    unresolved_cnt = sum(1 for f in findings if f.license_status == "restricted_unresolved")
    return LicensingAuditReport(
        total_tracked_data_files=sum(p.startswith("data/") for p in tracked_raw),
        yahoo_tracked_count=len(yahoo_tracked),
        nse_tracked_xbrl_count=len(nse_xmls),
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
