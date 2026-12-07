"""Schema grounding and versioned semantic layer for Quantour Phase 5.

Constructs a compact, versioned `SemanticCatalog` from existing Phase 1-4
DuckDB metadata (`industries`, `companies`, `reporting_periods`, `metrics`,
`v_comparable_peer_groups`) and industry adapters (`quantour.industries`),
exposing ONLY approved read-only analytical views (`v_*`) while excluding
secrets, local filesystem paths, and system tables.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from quantour.analytics.guards import enforce_aggregation_rule
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH, DbHandleOrPath, execute_readonly_sql
from quantour.industries.registry import get_adapter, list_supported_industries

CATALOG_VERSION = "phase5-semantic-v1"

# Strictly approved read-only SQL views exposed to Text-to-SQL and semantic inspection.
# Raw base tables and system tables are intentionally excluded, as are local filesystem paths.
APPROVED_VIEW_DEFINITIONS: dict[str, dict[str, Any]] = {
    "v_analytics_observations": {
        "purpose": "Primary validated observations view enriched with company, metric, period calendar, currency, aggregation_method, and full PDF provenance.",
        "grain": "1 row per (industry_id, company_id, period_id, metric_id, reporting_scope) valid observation",
        "default_filter": "Filter by industry_id ('telecom' or 'banking'); already filtered to validation_status = 'valid' AND canonical_value IS NOT NULL",
        "provenance_columns": ["observation_id", "source_id", "document_url", "source_page_number"],
        "excluded_columns": [],
    },
    "v_kpi_timeseries": {
        "purpose": "Calendar-scaffolded KPI series with pre-computed QoQ (qoq_diff, qoq_pct), YoY (yoy_diff, yoy_pct), rolling 4Q average, indexed_value, and source provenance.",
        "grain": "1 row per valid observation with calendar-aligned lag diagnostics",
        "default_filter": "Compare within one (company_id, reporting_scope, metric_id) or aligned scope_group",
        "provenance_columns": ["observation_id", "source_id", "document_url", "source_page_number"],
        "excluded_columns": [],
    },
    "v_peer_benchmarks": {
        "purpose": "Cross-company peer rankings, peer_mean, peer_min, peer_max, and delta vs peer mean isolated strictly per (industry_id, period_id, metric_id, scope_group).",
        "grain": "1 row per company observation ranked within its compatible scope_group",
        "default_filter": "Filter metric_id, period_id, scope_group together",
        "provenance_columns": ["observation_id", "source_id", "document_url", "source_page_number"],
        "excluded_columns": [],
    },
    "v_comparable_peer_groups": {
        "purpose": "Comparability catalog showing valid period coverage and whether peer_group_company_count >= 2 (is_peer_comparable).",
        "grain": "1 row per (industry_id, scope_group, reporting_scope, company_id, metric_id) series",
        "default_filter": "Use is_peer_comparable = TRUE before peer rankings",
        "provenance_columns": [],
        "excluded_columns": [],
    },
    "v_data_coverage_gaps": {
        "purpose": "Full 228-cell company x period x metric coverage matrix classifying valid, quarantined, missing_not_applicable, missing_unknown_not_disclosed, and unrecorded_gap.",
        "grain": "1 row per expected series x reporting period",
        "default_filter": "Use coverage_status != 'valid' to list missing or quarantined cells",
        "provenance_columns": [],
        "excluded_columns": [],
    },
    "v_observation_audit": {
        "purpose": "Audit ledger including valid, quarantined (e.g., TRAI M2M structural breaks or superseded filings), and structurally missing/N/A rows with review_reason.",
        "grain": "1 row per observation in observations",
        "default_filter": "Filter validation_status IN ('valid', 'quarantined', 'missing') explicitly",
        "provenance_columns": ["observation_id", "source_id", "document_url", "source_page_number"],
        "excluded_columns": [],
    },
    "v_source_provenance": {
        "purpose": "Source PDF registry with publisher, publication_date, sha256_checksum, download_status, document_url, and observation counts.",
        "grain": "1 row per ingested document/source",
        "default_filter": "Safe source lineage table (local server paths redacted)",
        "provenance_columns": ["source_id", "document_url"],
        "excluded_columns": ["local_path"],
    },
}

TELECOM_FORMULAS: dict[str, str] = {
    "qoq_pct": "((value_t - value_t_minus_1) / value_t_minus_1) * 100 for exact adjacent quarters (period_seq delta = 1)",
    "yoy_pct": "((value_t - value_t_minus_4) / value_t_minus_4) * 100 for exact 4-quarter gap (period_seq delta = 4)",
    "cagr": "(value_end / value_start) ^ (1 / years) - 1 (blocked when history < 8 quarters / 2.0 years unless overridden)",
    "ebitda_margin": "(ebitda / revenue) * 100 within identical company_id, period_id, reporting_scope, and Ind AS 116 basis",
    "capex_intensity_pct": "(capex / revenue) * 100 within identical company_id, period_id, and reporting_scope",
    "hhi": "SUM(market_share_pct_i^2) across valid TRAI wireless shares (scale 0..10,000; covered share >= 80%)",
    "revenue_growth_decomposition": "Delta Revenue = ARPU_Effect + Subscriber_Effect + Interaction_Effect, where Revenue(t) ≈ ARPU(t) * Subscribers(t) * 0.3",
    "indas116_wedge_inr_cr": "Reported_EBITDA (post-Ind AS 116) - Cash_EBITDA (pre-Ind AS 116)",
}

BANKING_FORMULAS: dict[str, str] = {
    "net_interest_income": "Interest Earned (Interest Income) - Interest Expended (Interest Expense) within identical 3-month standalone/consolidated filing context",
    "operating_income": "Net Interest Income + Other Income (Fee, Treasury, Recoveries) within exact 3-month flow context",
    "operating_profit": "Operating Income - Operating Expenses (Pre-Provision Operating Profit / PPOP)",
    "cost_to_income_ratio": "(Operating Expenses / Operating Income) * 100",
    "net_interest_margin": "Bank-reported quarterly annualised Net Interest Income / Average Earning Assets (%)",
    "credit_to_deposit_ratio": "(Period-End Net Advances / Period-End Total Deposits) * 100",
    "gross_npa_ratio": "(Gross Non-Performing Assets / Gross Advances) * 100",
    "net_npa_ratio": "(Net Non-Performing Assets / Net Advances) * 100",
    "provision_coverage_ratio": "Specific Loan-Loss Provisions / Gross Non-Performing Assets (%) excluding technical write-offs",
    "crar": "Basel III Total Capital (Tier 1 + Tier 2) / Risk-Weighted Assets (%)",
    "roa": "Annualised Profit After Tax / Average Total Assets (%) [HDFC non-annualised quarterly XBRL ROA is isolated outside peer comparison]",
}


class SemanticColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    data_type: str


class SemanticView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view_name: str
    purpose: str
    grain: str
    default_filter: str
    columns: list[SemanticColumn]
    provenance_columns: list[str] = Field(default_factory=list)


class SemanticRelationship(BaseModel):
    model_config = ConfigDict(extra="forbid")
    left_view: str
    right_view: str
    join_keys: list[str]
    relationship: str


class SemanticIndustry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry_id: str
    industry_name: str
    default_currency: str
    description: str


class SemanticCompany(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str
    industry_id: str
    company_name: str
    legal_entity_name: str
    ticker: str | None = None
    default_reporting_scope: str
    observed_reporting_scopes: list[str] = Field(default_factory=list)
    observed_scope_groups: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)


class SemanticPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_id: str
    fiscal_period_code: str
    fiscal_year: str
    period_label: str
    period_start_date: str
    period_end_date: str
    period_seq: int
    aliases: list[str] = Field(default_factory=list)


class SemanticMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str
    industry_id: str
    metric_name: str
    category: str
    canonical_unit: str
    default_currency: str
    aggregation_method: str
    is_time_additive: bool
    is_peer_summable: bool
    comparability_notes: str
    expected_min: float | None = None
    expected_max: float | None = None
    observed_scope_groups: list[str] = Field(default_factory=list)
    formula: str | None = None
    aliases: list[str] = Field(default_factory=list)


class SemanticScopeGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_group: str
    industry_id: str | None = None
    description: str
    compatible_scopes: list[str]
    peer_comparable: bool
    observed_companies: list[str] = Field(default_factory=list)
    observed_metrics: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)


class SemanticCatalog(BaseModel):
    """Complete versioned schema-grounding & financial methodology catalog."""

    model_config = ConfigDict(extra="forbid")

    catalog_version: str = CATALOG_VERSION
    dataset_version: str
    supported_industries: list[str]
    industries: list[SemanticIndustry]
    companies: list[SemanticCompany]
    reporting_periods: list[SemanticPeriod]
    metrics: list[SemanticMetric]
    scope_groups: list[SemanticScopeGroup]
    approved_views: list[SemanticView]
    table_relationships: list[SemanticRelationship]
    formulas: dict[str, str]
    aggregation_rules: dict[str, str]
    comparability_constraints: list[str]
    provenance_requirements: list[str]
    company_aliases: dict[str, str]
    metric_aliases: dict[str, str]
    period_aliases: dict[str, str]
    scope_aliases: dict[str, str]

    def allowed_view_names(self) -> set[str]:
        return {v.view_name for v in self.approved_views}

    def view_columns_map(self) -> dict[str, set[str]]:
        return {
            v.view_name: {c.name.lower() for c in v.columns}
            for v in self.approved_views
        }

    def get_metric(self, metric_id: str) -> SemanticMetric | None:
        key = metric_id.strip().lower()
        for m in self.metrics:
            if m.metric_id == key:
                return m
        return None

    def get_company(self, company_id: str) -> SemanticCompany | None:
        key = company_id.strip().lower()
        for c in self.companies:
            if c.company_id == key:
                return c
        return None

    def get_period(self, period_id: str) -> SemanticPeriod | None:
        key = period_id.strip()
        for p in self.reporting_periods:
            if p.period_id == key:
                return p
        return None

    def latest_period_id(self) -> str | None:
        if not self.reporting_periods:
            return None
        return max(self.reporting_periods, key=lambda p: p.period_seq).period_id

    def earliest_period_id(self) -> str | None:
        if not self.reporting_periods:
            return None
        return min(self.reporting_periods, key=lambda p: p.period_seq).period_id

    def to_compact_prompt_context(
        self,
        *,
        industry_id: str = "telecom",
        max_chars: int = 5800,
    ) -> str:
        """Serialize catalog into a compact token-efficient prompt block (<~1.5k tokens)."""
        lines: list[str] = [
            f"Quantour Semantic Catalog v={self.catalog_version} dataset={self.dataset_version} industry={industry_id}",
            "COMPANIES: "
            + "; ".join(
                f"{c.company_id} ({c.company_name}, default_scope={c.default_reporting_scope}, groups={','.join(c.observed_scope_groups)})"
                for c in self.companies
                if c.industry_id == industry_id
            ),
            "PERIODS (oldest->latest): "
            + ", ".join(
                f"{p.period_id}[{p.fiscal_period_code}]"
                for p in sorted(self.reporting_periods, key=lambda item: item.period_seq)
            ),
            "METRICS:",
        ]
        for m in self.metrics:
            if m.industry_id != industry_id:
                continue
            lines.append(
                f"- {m.metric_id}: {m.metric_name} | unit={m.canonical_unit} ({m.default_currency}) | agg={m.aggregation_method} | time_sum={m.is_time_additive} peer_sum={m.is_peer_summable} | scopes={','.join(m.observed_scope_groups)}"
            )
        lines.append("SCOPE_GROUPS:")
        ind_companies = {c.company_id for c in self.companies if c.industry_id == industry_id}
        for sg in self.scope_groups:
            if sg.industry_id is not None and sg.industry_id != industry_id:
                continue
            if sg.industry_id is None and sg.observed_companies and not (set(sg.observed_companies) & ind_companies):
                continue
            lines.append(
                f"- {sg.scope_group} (peer_comparable={sg.peer_comparable}): scopes=[{','.join(sg.compatible_scopes)}] companies=[{','.join(sg.observed_companies)}]"
            )
        lines.append("APPROVED_VIEWS (DuckDB SQL ONLY):")
        for v in self.approved_views:
            col_list = ", ".join(c.name for c in v.columns)
            lines.append(f"- {v.view_name}: {v.purpose} Columns: {col_list}")
        lines.append("COMPARABILITY_RULES:")
        for idx, rule in enumerate(self.comparability_constraints, 1):
            r_low = rule.lower()
            if industry_id == "banking" and any(t in r_low for t in ("ind as 116", "trai", "jio", "airtel", "ebitda", "tele")):
                continue
            if industry_id == "telecom" and any(b in r_low for b in ("banking", "hdfc", "icici", "axis", "casa", "gnpa", "crar", "advances")):
                continue
            lines.append(f"{idx}. {rule}")
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[: max_chars - 24] + "\n...[truncated safely]"
        return text


def _normalize_text_for_match(text: str) -> str:
    lowered = text.lower().strip()
    lowered = re.sub(r"['’]s\b", "", lowered)
    lowered = re.sub(r"[/_,.-]+", " ", lowered)
    lowered = re.sub(r"\s+", " ", lowered)
    return lowered


def _compute_dataset_fingerprint(db: QuantourDatabase, db_path: Path | None) -> str:
    obs = execute_readonly_sql(
        "SELECT COUNT(*) AS cnt, MAX(ingested_at) AS max_ing FROM observations",
        db=db,
    )
    src = execute_readonly_sql("SELECT COUNT(*) AS cnt FROM sources", db=db)
    val = execute_readonly_sql("SELECT MAX(run_timestamp) AS max_val FROM validation_issues", db=db)
    payload = {
        "obs_cnt": int(obs["cnt"].iloc[0]) if not obs.empty else 0,
        "max_ing": str(obs["max_ing"].iloc[0]) if not obs.empty else "",
        "src_cnt": int(src["cnt"].iloc[0]) if not src.empty else 0,
        "max_val": str(val["max_val"].iloc[0]) if not val.empty else "",
        "size": db_path.stat().st_size if db_path and db_path.exists() else 0,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def build_semantic_catalog(
    *,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
) -> SemanticCatalog:
    """Build the live versioned `SemanticCatalog` from read-only DuckDB + adapters (cached cleanly per DB state)."""
    from quantour.api.cache import get_ro_cache

    norm_key = industry_id.strip().lower() if industry_id is not None else "__all__"
    if isinstance(db, QuantourDatabase):
        if not db.read_only:
            raise PermissionError(
                "build_semantic_catalog requires a read_only=True QuantourDatabase."
            )
        return get_ro_cache().get_or_compute(
            db_path=db.db_path,
            namespace="semantic_catalog",
            key=norm_key,
            builder=lambda: _build_catalog_from_ro_db(db, db.db_path, industry_id=industry_id),
        )

    target_path = Path(db) if db is not None else Path(db_path)

    def _open_and_build() -> SemanticCatalog:
        with QuantourDatabase(target_path, read_only=True) as ro_db:
            return _build_catalog_from_ro_db(ro_db, target_path, industry_id=industry_id)

    return get_ro_cache().get_or_compute(
        db_path=target_path,
        namespace="semantic_catalog",
        key=norm_key,
        builder=_open_and_build,
    )


def _build_catalog_from_ro_db(
    db: QuantourDatabase,
    db_path: Path,
    *,
    industry_id: str | None = None,
) -> SemanticCatalog:
    all_supported = list_supported_industries()
    if industry_id is not None:
        norm_ind = industry_id.strip().lower()
        if norm_ind not in all_supported:
            raise ValueError(f"Unsupported industry_id={industry_id!r}; expected one of {all_supported}.")
        supported = [norm_ind]
    else:
        supported = all_supported
    dataset_version = _compute_dataset_fingerprint(db, db_path)

    placeholders = ", ".join("?" for _ in supported)
    ind_df = execute_readonly_sql(
        f"""
        SELECT industry_id, industry_name, default_currency, description
        FROM industries
        WHERE industry_id IN ({placeholders})
        ORDER BY industry_id
        """,
        supported,
        db=db,
    )
    industries = [
        SemanticIndustry(
            industry_id=str(r["industry_id"]),
            industry_name=str(r["industry_name"]),
            default_currency=str(r["default_currency"]),
            description=str(r["description"] or "").strip(),
        )
        for _, r in ind_df.iterrows()
    ]
    ind_currency_map = {ind.industry_id: ind.default_currency for ind in industries}

    # Aliases & config metadata per implemented industry
    company_aliases: dict[str, str] = {}
    metric_aliases: dict[str, str] = {}
    period_aliases: dict[str, str] = {}
    scope_aliases: dict[str, str] = {}
    raw_scope_cfg: dict[str, dict[str, Any]] = {}
    scope_industry_map: dict[str, str] = {}
    if "telecom" in supported:
        from quantour.industries.telecom.metrics import get_telecom_aliases, load_telecom_config

        scope_aliases.update(
            {
                "india mobile": "india_operator_reported",
                "india reported": "india_operator_reported",
                "india operator": "india_operator_reported",
                "rjil": "india_operator_reported",
                "rjil standalone": "india_operator_reported",
                "jio standalone": "india_operator_reported",
                "india operations": "india_operator_reported",
                "consolidated india": "india_operator_reported",
                "jpl": "jpl_digital_consolidated",
                "jpl consolidated": "jpl_digital_consolidated",
                "jio platforms": "jpl_digital_consolidated",
                "jio platforms consolidated": "jpl_digital_consolidated",
                "digital services": "jpl_digital_consolidated",
                "digital services jpl": "jpl_digital_consolidated",
                "airtel consolidated": "airtel_consolidated_group",
                "airtel global": "airtel_consolidated_group",
                "global consolidated": "airtel_consolidated_group",
                "consolidated group": "airtel_consolidated_group",
                "cash ebitda": "pre_indas116_cash",
                "pre ind as 116": "pre_indas116_cash",
                "pre indas 116": "pre_indas116_cash",
                "pre indas116": "pre_indas116_cash",
                "trai": "trai_regulatory_wireless",
                "regulatory": "trai_regulatory_wireless",
                "trai wireless": "trai_regulatory_wireless",
            }
        )
        t_aliases = get_telecom_aliases()
        for k, v in t_aliases.get("companies", {}).items():
            company_aliases[_normalize_text_for_match(k)] = v
        for k, v in t_aliases.get("metrics", {}).items():
            metric_aliases[_normalize_text_for_match(k)] = v
        for k, v in t_aliases.get("periods", {}).items():
            period_aliases[_normalize_text_for_match(k)] = v
        cfg_groups = load_telecom_config().get("scope_groups", {})
        if isinstance(cfg_groups, dict):
            for sg_name, sg_val in cfg_groups.items():
                raw_scope_cfg[str(sg_name)] = sg_val if isinstance(sg_val, dict) else {"compatible_scopes": list(sg_val)}
                scope_industry_map[str(sg_name)] = "telecom"

    if "banking" in supported:
        from quantour.industries.banking.metrics import get_banking_aliases, load_banking_config

        scope_aliases.update(
            {
                "banking standalone": "banking_standalone",
                "bank standalone": "banking_standalone",
                "standalone bank": "banking_standalone",
                "standalone banking": "banking_standalone",
                "standalone": "banking_standalone",
                "banking consolidated": "banking_consolidated",
                "consolidated banking": "banking_consolidated",
                "hdfc consolidated": "banking_consolidated",
                "icici consolidated": "banking_consolidated",
                "axis consolidated": "banking_consolidated",
                "non annualised roa": "hdfc_non_annualised_roa",
                "non annualized roa": "hdfc_non_annualised_roa",
            }
        )
        b_cfg = load_banking_config()
        b_aliases = get_banking_aliases()
        for k, v in b_aliases.get("companies", {}).items():
            company_aliases[_normalize_text_for_match(k)] = v
        for k, v in b_aliases.get("metrics", {}).items():
            metric_aliases[_normalize_text_for_match(k)] = v
        for k, v in b_aliases.get("periods", {}).items():
            period_aliases[_normalize_text_for_match(k)] = v
        b_groups = b_cfg.get("scope_groups", {})
        if isinstance(b_groups, dict):
            for sg_name, sg_scopes_list in b_groups.items():
                raw_scope_cfg[str(sg_name)] = {
                    "compatible_scopes": list(sg_scopes_list) if isinstance(sg_scopes_list, list) else [],
                    "description": (
                        "Standalone Indian Bank filings (SEBI Reg 33 / RBI IRAC)"
                        if sg_name == "banking_standalone"
                        else (
                            "Consolidated Group filings incl. non-banking subsidiaries"
                            if sg_name == "banking_consolidated"
                            else "Quarantined non-annualised quarterly HDFC XBRL ROA"
                        )
                    ),
                }
                scope_industry_map[str(sg_name)] = "banking"

    # Companies + observed scopes
    comp_df = execute_readonly_sql(
        f"""
        SELECT company_id, industry_id, company_name, legal_entity_name, ticker, default_reporting_scope
        FROM companies
        WHERE industry_id IN ({placeholders})
        ORDER BY company_id
        """,
        supported,
        db=db,
    )
    obs_comp_scopes = execute_readonly_sql(
        "SELECT DISTINCT company_id, reporting_scope, scope_group FROM observations",
        db=db,
    )
    comp_scopes_map: dict[str, set[str]] = {}
    comp_groups_map: dict[str, set[str]] = {}
    for _, row in obs_comp_scopes.iterrows():
        cid = str(row["company_id"])
        comp_scopes_map.setdefault(cid, set()).add(str(row["reporting_scope"]))
        comp_groups_map.setdefault(cid, set()).add(str(row["scope_group"]))

    companies: list[SemanticCompany] = []
    for _, r in comp_df.iterrows():
        cid = str(r["company_id"])
        company_aliases.setdefault(cid, cid)
        company_aliases.setdefault(_normalize_text_for_match(str(r["company_name"])), cid)
        aliases_for_co = sorted(k for k, v in company_aliases.items() if v == cid)
        companies.append(
            SemanticCompany(
                company_id=cid,
                industry_id=str(r["industry_id"]),
                company_name=str(r["company_name"]),
                legal_entity_name=str(r["legal_entity_name"]),
                ticker=str(r["ticker"]) if r["ticker"] is not None else None,
                default_reporting_scope=str(r["default_reporting_scope"]),
                observed_reporting_scopes=sorted(comp_scopes_map.get(cid, set())),
                observed_scope_groups=sorted(comp_groups_map.get(cid, set())),
                aliases=aliases_for_co,
            )
        )

    # Reporting periods
    per_df = execute_readonly_sql(
        """
        SELECT
            period_id,
            fiscal_period_code,
            fiscal_year,
            period_label,
            CAST(period_start_date AS VARCHAR) AS period_start_date,
            CAST(period_end_date AS VARCHAR) AS period_end_date,
            DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
        FROM reporting_periods
        ORDER BY period_start_date
        """,
        db=db,
    )
    reporting_periods: list[SemanticPeriod] = []
    for _, r in per_df.iterrows():
        pid = str(r["period_id"])
        fcode = str(r["fiscal_period_code"])
        period_aliases.setdefault(_normalize_text_for_match(pid), pid)
        period_aliases.setdefault(_normalize_text_for_match(fcode), pid)
        aliases_for_p = sorted(k for k, v in period_aliases.items() if v == pid)
        reporting_periods.append(
            SemanticPeriod(
                period_id=pid,
                fiscal_period_code=fcode,
                fiscal_year=str(r["fiscal_year"]),
                period_label=str(r["period_label"]),
                period_start_date=str(r["period_start_date"]),
                period_end_date=str(r["period_end_date"]),
                period_seq=int(r["period_seq"]),
                aliases=aliases_for_p,
            )
        )

    # Extra common phrasing aliases for metrics
    if "telecom" in supported:
        metric_aliases.update(
            {
                "rev": "revenue",
                "sales": "revenue",
                "top line": "revenue",
                "margin": "ebitda_margin",
                "operating margin": "ebitda_margin",
                "ebitda %": "ebitda_margin",
                "capex intensity": "capex",
                "capital intensity": "capex",
                "subs": "subscribers",
                "customer": "subscribers",
                "customers": "subscribers",
                "subscriber": "subscribers",
                "wireless subscribers": "subscribers",
                "hhi": "market_share",
                "market concentration": "market_share",
                "share": "market_share",
            }
        )
    if "banking" in supported:
        metric_aliases.update(
            {
                "nii": "net_interest_income",
                "net interest income": "net_interest_income",
                "net interest earnings": "net_interest_income",
                "nim": "net_interest_margin",
                "net interest margin": "net_interest_margin",
                "gnpa": "gross_npa_ratio",
                "gnpa ratio": "gross_npa_ratio",
                "gross npa ratio": "gross_npa_ratio",
                "gross npa %": "gross_npa_ratio",
                "gross npa": "gross_npa",
                "nnpa": "net_npa_ratio",
                "net npa ratio": "net_npa_ratio",
                "net npa": "net_npa_ratio",
                "pcr": "provision_coverage_ratio",
                "provision coverage": "provision_coverage_ratio",
                "provision coverage ratio": "provision_coverage_ratio",
                "casa": "casa_ratio",
                "casa ratio": "casa_ratio",
                "cd ratio": "credit_to_deposit_ratio",
                "credit to deposit": "credit_to_deposit_ratio",
                "credit deposit ratio": "credit_to_deposit_ratio",
                "ldr": "credit_to_deposit_ratio",
                "loan to deposit": "credit_to_deposit_ratio",
                "crar": "crar",
                "car": "crar",
                "capital adequacy": "crar",
                "capital adequacy ratio": "crar",
                "cet1": "cet1_ratio",
                "cet 1": "cet1_ratio",
                "cet1 ratio": "cet1_ratio",
                "roa": "roa",
                "return on assets": "roa",
                "pat": "profit_after_tax",
                "net profit": "profit_after_tax",
                "profit after tax": "profit_after_tax",
                "ppop": "operating_profit",
                "operating profit": "operating_profit",
                "operating income": "operating_income",
                "cti": "cost_to_income_ratio",
                "cost to income": "cost_to_income_ratio",
                "cost to income ratio": "cost_to_income_ratio",
                "advances": "advances",
                "net advances": "advances",
                "loan book": "advances",
                "loans": "advances",
                "deposits": "deposits",
                "total deposits": "deposits",
                "total assets": "total_assets",
                "assets": "total_assets",
                "interest income": "interest_income",
                "interest earned": "interest_income",
                "interest expense": "interest_expense",
                "interest expended": "interest_expense",
            }
        )

    met_df = execute_readonly_sql(
        f"""
        SELECT metric_id, industry_id, metric_name, category, canonical_unit,
               aggregation_method, comparability_notes, expected_min, expected_max
        FROM metrics
        WHERE industry_id IN ({placeholders})
        ORDER BY metric_id
        """,
        supported,
        db=db,
    )
    # The catalog needs validated dimension keys. The analytics view also joins
    # filing and fiscal-period detail, which can exhaust the small public DB budget.
    scope_observations = execute_readonly_sql(
        f"""
        SELECT DISTINCT o.scope_group, o.reporting_scope, o.company_id, o.metric_id, o.industry_id
        FROM observations o
        JOIN metrics m ON m.industry_id = o.industry_id AND m.metric_id = o.metric_id
        WHERE o.industry_id IN ({placeholders})
          AND o.validation_status = 'valid' AND o.canonical_value IS NOT NULL
        ORDER BY o.scope_group, o.company_id, o.metric_id, o.industry_id
        """,
        supported,
        db=db,
    )
    met_sg_map: dict[str, set[str]] = {}
    for _, row in scope_observations.iterrows():
        met_sg_map.setdefault(str(row["metric_id"]), set()).add(str(row["scope_group"]))

    formula_lookup = {
        "ebitda_margin": TELECOM_FORMULAS["ebitda_margin"],
        "capex": TELECOM_FORMULAS["capex_intensity_pct"],
        "market_share": TELECOM_FORMULAS["hhi"],
        "revenue": TELECOM_FORMULAS["revenue_growth_decomposition"],
        **BANKING_FORMULAS,
    }
    metrics: list[SemanticMetric] = []
    for _, r in met_df.iterrows():
        mid = str(r["metric_id"])
        ind = str(r["industry_id"])
        agg = str(r["aggregation_method"])
        unit = str(r["canonical_unit"])
        metric_aliases.setdefault(_normalize_text_for_match(mid), mid)
        metric_aliases.setdefault(_normalize_text_for_match(str(r["metric_name"])), mid)
        peer_sum_diags = enforce_aggregation_rule(
            agg, "peer_sum", canonical_unit=unit, raise_on_violation=False
        )
        metrics.append(
            SemanticMetric(
                metric_id=mid,
                industry_id=ind,
                metric_name=str(r["metric_name"]),
                category=str(r["category"]),
                canonical_unit=unit,
                default_currency=ind_currency_map.get(ind, "INR"),
                aggregation_method=agg,
                is_time_additive=(agg == "flow_sum"),
                is_peer_summable=not any(d.severity == "ERROR" for d in peer_sum_diags),
                comparability_notes=str(r["comparability_notes"]),
                expected_min=float(r["expected_min"]) if r["expected_min"] is not None else None,
                expected_max=float(r["expected_max"]) if r["expected_max"] is not None else None,
                observed_scope_groups=sorted(met_sg_map.get(mid, set())),
                formula=formula_lookup.get(mid),
                aliases=sorted(k for k, v in metric_aliases.items() if v == mid),
            )
        )

    # Scope groups
    sg_scopes: dict[str, set[str]] = {}
    sg_cos: dict[str, set[str]] = {}
    sg_mets: dict[str, set[str]] = {}
    for _, row in scope_observations.iterrows():
        sg = str(row["scope_group"])
        sg_scopes.setdefault(sg, set()).add(str(row["reporting_scope"]))
        sg_cos.setdefault(sg, set()).add(str(row["company_id"]))
        sg_mets.setdefault(sg, set()).add(str(row["metric_id"]))
        if sg not in scope_industry_map and row.get("industry_id"):
            scope_industry_map[sg] = str(row["industry_id"])

    ordered_sgs = list(dict.fromkeys([*raw_scope_cfg.keys(), *sorted(sg_scopes.keys())]))
    scope_groups: list[SemanticScopeGroup] = []
    for sg in ordered_sgs:
        cfg = raw_scope_cfg.get(sg, {})
        compat = list(cfg.get("compatible_scopes", [])) if isinstance(cfg, dict) else []
        for s in sorted(sg_scopes.get(sg, set())):
            if s not in compat:
                compat.append(s)
        companies_in_sg = sorted(sg_cos.get(sg, set()))
        scope_aliases.setdefault(_normalize_text_for_match(sg), sg)
        for s in compat:
            scope_aliases.setdefault(_normalize_text_for_match(s), sg)
        scope_groups.append(
            SemanticScopeGroup(
                scope_group=sg,
                industry_id=scope_industry_map.get(sg),
                description=str(cfg.get("description", "")).strip() if isinstance(cfg, dict) else "",
                compatible_scopes=compat,
                peer_comparable=len(companies_in_sg) >= 2,
                observed_companies=companies_in_sg,
                observed_metrics=sorted(sg_mets.get(sg, set())),
                aliases=sorted(k for k, v in scope_aliases.items() if v == sg),
            )
        )

    # Approved view schemas queried live from information_schema.columns (filtered strictly)
    col_df = execute_readonly_sql(
        """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'main'
        ORDER BY table_name, ordinal_position
        """,
        db=db,
    )
    cols_by_view: dict[str, list[SemanticColumn]] = {}
    for _, row in col_df.iterrows():
        vname = str(row["table_name"])
        if vname not in APPROVED_VIEW_DEFINITIONS:
            continue
        cname = str(row["column_name"])
        excluded = set(APPROVED_VIEW_DEFINITIONS[vname].get("excluded_columns", []))
        if cname in excluded:
            continue
        cols_by_view.setdefault(vname, []).append(
            SemanticColumn(name=cname, data_type=str(row["data_type"]))
        )

    approved_views = [
        SemanticView(
            view_name=vname,
            purpose=meta["purpose"],
            grain=meta["grain"],
            default_filter=meta["default_filter"],
            columns=cols_by_view.get(vname, []),
            provenance_columns=list(meta["provenance_columns"]),
        )
        for vname, meta in APPROVED_VIEW_DEFINITIONS.items()
    ]

    relationships = [
        SemanticRelationship(
            left_view="v_analytics_observations",
            right_view="v_kpi_timeseries",
            join_keys=["observation_id"],
            relationship="1:1 enriched observation to calendar-scaffolded QoQ/YoY row",
        ),
        SemanticRelationship(
            left_view="v_analytics_observations",
            right_view="v_peer_benchmarks",
            join_keys=["observation_id"],
            relationship="1:1 valid observation to peer rank and peer mean slice",
        ),
        SemanticRelationship(
            left_view="v_analytics_observations",
            right_view="v_source_provenance",
            join_keys=["source_id"],
            relationship="N:1 observation to official PDF source metadata",
        ),
    ]

    # Ensure adapters load cleanly cleanly as sanity check
    for ind_id in supported:
        get_adapter(ind_id)

    active_formulas: dict[str, str] = {}
    agg_rules: dict[str, str] = {
        "flow_sum": "Quarterly flow metrics (revenue, ebitda, capex, interest_income, net_interest_income, profit_after_tax) can be summed across contiguous periods or comparable peers within identical industry, unit, currency, and scope_group.",
        "point_in_time": "Stock/rate KPIs (subscribers, arpu, deposits, advances, gross_npa, total_assets) MUST NEVER be summed across quarters; use latest snapshot or point-in-time comparisons.",
        "ratio": "Percentages/ratios (ebitda_margin, net_interest_margin, casa_ratio, crar, cet1_ratio, gross_npa_ratio, net_npa_ratio, provision_coverage_ratio, cost_to_income_ratio, credit_to_deposit_ratio, roa) MUST NEVER be summed across quarters or peers.",
    }
    caveats: list[str] = []
    if "telecom" in supported:
        active_formulas.update(TELECOM_FORMULAS)
        agg_rules["share_percent"] = (
            "TRAI subscriber market share; covered-peer sum <= 100%, remainder belongs to uncovered operators (e.g., BSNL/MTNL)."
        )
        caveats.extend(
            [
                "Never mix scope_group='india_operator_reported' with 'airtel_consolidated_group' (includes Africa/Indus Towers) or 'jpl_digital_consolidated' (includes digital platforms/FTTH).",
                "Never mix post-Ind AS 116 EBITDA (scope_group='india_operator_reported') with Cash EBITDA pre-Ind AS 116 (scope_group='pre_indas116_cash').",
                "Use scope_group='trai_regulatory_wireless' for national Mobile + FWA and HHI. TRAI mobile-only and rural wireless data use separate scopes. Airtel's 2025-Q4 M2M break remains quarantined.",
                "Reliance Jio quarterly standalone capex is not broken out (validation_status='missing'); RJIL EBITDA margin is disclosed for 2025-Q2, 2025-Q3, and 2026-Q3 only.",
                "Covered top-3 telecom totals (Jio + Airtel + Vi) are not full Indian telecom sector totals.",
            ]
        )
    if "banking" in supported:
        active_formulas.update(BANKING_FORMULAS)
        caveats.extend(
            [
                "Never mix scope_group='banking_standalone' with 'banking_consolidated' (Consolidated includes insurance/NBFC subsidiaries and omits certain bank-only Basel III/NPA breakdowns).",
                "HDFC Bank SEBI Reg 33 XBRL reports non-annualised quarterly ROA (~0.45%-0.49%) quarantined under 'hdfc_non_annualised_roa'; never average or compare it against annualised ICICI and Axis ROA.",
                "Advances strictly measure Period-End Net Advances (Schedule 9), never Gross Advances.",
                "HDFC Bank and Axis Bank headline Period-End (MEB) CASA Ratio whereas ICICI Bank headlines Quarterly Average (QAB) CASA Ratio.",
                "Covered 3-bank totals (HDFC Bank + ICICI Bank + Axis Bank, ~24-25% of SCB deposits) MUST NOT be presented as Indian banking-sector totals.",
            ]
        )
    caveats.extend(
        [
            "Never mix observations across industry_id ('telecom' vs 'banking') inside aggregates or comparisons.",
            "Never fabricate missing values or render missing NULLs as 0.0.",
            "Distinguish percentage changes (% QoQ/YoY on flows/stocks) from percentage-point/bps changes (pp/bps QoQ/YoY on margins, CASA, GNPA, CRAR).",
        ]
    )

    return SemanticCatalog(
        catalog_version=CATALOG_VERSION,
        dataset_version=dataset_version,
        supported_industries=supported,
        industries=industries,
        companies=companies,
        reporting_periods=reporting_periods,
        metrics=metrics,
        scope_groups=scope_groups,
        approved_views=approved_views,
        table_relationships=relationships,
        formulas=active_formulas,
        aggregation_rules=agg_rules,
        comparability_constraints=caveats,
        provenance_requirements=[
            "Every numeric result row must trace back to valid DuckDB observations and preserve source_id, document_url, and source_page_number when available.",
            "Descriptive analytics must never assert unverified causal reasons.",
        ],
        company_aliases=company_aliases,
        metric_aliases=metric_aliases,
        period_aliases=period_aliases,
        scope_aliases=scope_aliases,
    )


def resolve_aliases_in_text(
    text: str,
    alias_map: dict[str, str],
) -> list[str]:
    norm = _normalize_text_for_match(text)
    occupied: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []

    for alias in sorted(alias_map.keys(), key=len, reverse=True):
        if not alias:
            continue
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
        for m in pattern.finditer(norm):
            start, end = m.span()
            if any(not (end <= o_start or start >= o_end) for o_start, o_end in occupied):
                continue
            occupied.append((start, end))
            found.append((start, alias_map[alias]))

    ordered: list[str] = []
    for _, canonical in sorted(found, key=lambda item: item[0]):
        if canonical not in ordered:
            ordered.append(canonical)
    return ordered


def resolve_companies_from_text(
    text: str,
    catalog: SemanticCatalog,
    *,
    industry_id: str | None = None,
) -> list[str]:
    """Deterministically resolve canonical company IDs mentioned in natural language."""
    matches = resolve_aliases_in_text(text, catalog.company_aliases)
    if industry_id is None:
        return matches
    allowed = {c.company_id for c in catalog.companies if c.industry_id == industry_id}
    return [m for m in matches if m in allowed]


def resolve_metrics_from_text(
    text: str,
    catalog: SemanticCatalog,
    *,
    industry_id: str | None = None,
) -> list[str]:
    """Deterministically resolve canonical metric IDs mentioned in natural language."""
    aliases = catalog.metric_aliases
    if industry_id is not None:
        allowed = {m.metric_id for m in catalog.metrics if m.industry_id == industry_id}
        aliases = {k: v for k, v in aliases.items() if v in allowed}
    matches = resolve_aliases_in_text(text, aliases)
    if not matches and aliases.get("revenue") == "revenue" and re.search(
        r"\bhow much\b[^?!.]*\b(?:bring|take) in\b", text, re.IGNORECASE
    ):
        return ["revenue"]
    return matches


def infer_industry_from_catalog(
    text: str,
    catalog: SemanticCatalog,
    *,
    preferred_industry_id: str | None = None,
) -> str:
    """Infer target `industry_id` ('telecom' or 'banking') from text cues and matched catalog symbols."""
    if preferred_industry_id and preferred_industry_id in catalog.supported_industries:
        return preferred_industry_id
    q_low = text.lower()
    companies = resolve_companies_from_text(text, catalog)
    metrics = resolve_metrics_from_text(text, catalog)
    scope = resolve_scope_group_from_text(text, catalog)

    ind_scores: dict[str, int] = {ind: 0 for ind in catalog.supported_industries}
    for cid in companies:
        c = catalog.get_company(cid)
        if c and c.industry_id in ind_scores:
            ind_scores[c.industry_id] += 3
    for mid in metrics:
        m = catalog.get_metric(mid)
        if m and m.industry_id in ind_scores:
            ind_scores[m.industry_id] += 2
    if scope:
        for sg in catalog.scope_groups:
            if sg.scope_group == scope and sg.industry_id in ind_scores:
                ind_scores[sg.industry_id] += 3

    banking_cues = (
        "bank", "banking", "npa", "gnpa", "nnpa", "nim", "nii", "casa", "crar", "cet1",
        "rbi", "advances", "deposits", "roa", "credit cost", "pcr", "loan", "basel",
    )
    telecom_cues = (
        "telecom", "arpu", "ebitda", "trai", "subscriber", "airfiber", "5g", "ind as 116",
        "capex intensity", "qpir", "operator",
    )
    if any(re.search(rf"\b{re.escape(c)}\b", q_low) for c in banking_cues) and "banking" in ind_scores:
        ind_scores["banking"] += 2
    if any(re.search(rf"\b{re.escape(c)}\b", q_low) for c in telecom_cues) and "telecom" in ind_scores:
        ind_scores["telecom"] += 2

    best = max(ind_scores.items(), key=lambda item: (item[1], item[0] == "telecom"))
    if best[1] > 0:
        return best[0]
    return "telecom" if "telecom" in catalog.supported_industries else catalog.supported_industries[0]


_CALENDAR_QUARTER_RE = re.compile(
    r"\b(?:(?P<year_first>(?:19|20)\d{2})\s*[-/\u2013\u2014]?\s*Q(?P<quarter_last>[1-4])"
    r"|Q(?P<quarter_first>[1-4])\s*[-/\u2013\u2014]?\s*(?P<year_last>(?:19|20)\d{2}))\b",
    re.IGNORECASE,
)
_FY_QUARTER_RE = re.compile(
    r"\b(?:(?:Q(?P<prefix_q>[1-4])|(?P<suffix_q>[1-4])Q)\s*[-/]?\s*FY\s*(?P<year_last>\d{4}|\d{2})"
    r"|FY\s*(?P<year_first>\d{4}|\d{2})\s*[-/]?\s*Q(?P<quarter_last>[1-4]))\b",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_MONTH_TO_CALENDAR_Q: dict[str, int] = {
    "jan": 1, "feb": 1, "mar": 1,
    "apr": 2, "may": 2, "jun": 2,
    "jul": 3, "aug": 3, "sep": 3,
    "oct": 4, "nov": 4, "dec": 4,
}


def _calendar_quarter_id(match: re.Match[str]) -> str:
    year = match.group("year_first") or match.group("year_last")
    quarter = match.group("quarter_last") or match.group("quarter_first")
    return f"{year}-Q{quarter}"


def _fiscal_quarter_id(match: re.Match[str]) -> str:
    quarter = int(match.group("prefix_q") or match.group("suffix_q") or match.group("quarter_last"))
    year = int(match.group("year_first") or match.group("year_last"))
    if year < 100:
        year += 2000
    # Indian fiscal years end in March. Q1 FY27 starts in April 2026.
    return f"{year if quarter == 4 else year - 1}-Q{quarter % 4 + 1}"


def extract_out_of_coverage_periods(
    text: str,
    catalog: SemanticCatalog,
    *,
    include_month_year: bool = False,
) -> list[str]:
    """Extract explicit calendar/fiscal period references that lie outside `catalog.reporting_periods`.

    Prevents downstream query routing from silently falling back to covered quarters or
    all-period averages when the user asked about an unavailable period (e.g., 2025-Q1 or 2026-Q4).
    """
    known_periods = {p.period_id for p in catalog.reporting_periods}
    out: list[str] = []

    def _add_if_missing(cal_period: str) -> None:
        if cal_period not in known_periods and cal_period not in out:
            out.append(cal_period)

    normalized = _FY_QUARTER_RE.sub(_fiscal_quarter_id, text)
    for match in _CALENDAR_QUARTER_RE.finditer(normalized):
        _add_if_missing(_calendar_quarter_id(match))

    if include_month_year:
        for m in _MONTH_YEAR_RE.finditer(text):
            mon_key = m.group(1)[:3].lower()
            cal_q = _MONTH_TO_CALENDAR_Q.get(mon_key)
            if cal_q is not None:
                _add_if_missing(f"{m.group(2)}-Q{cal_q}")

    return out


def resolve_periods_from_text(text: str, catalog: SemanticCatalog) -> list[str]:
    """Deterministically resolve canonical period IDs mentioned in natural language."""
    normalized = _FY_QUARTER_RE.sub(_fiscal_quarter_id, text)
    normalized = _CALENDAR_QUARTER_RE.sub(_calendar_quarter_id, normalized)
    return resolve_aliases_in_text(normalized, catalog.period_aliases)


def resolve_scope_group_from_text(text: str, catalog: SemanticCatalog) -> str | None:
    """Resolve an explicit reporting scope group cue if mentioned in text."""
    norm = _normalize_text_for_match(text)
    for alias in sorted(catalog.scope_aliases.keys(), key=len, reverse=True):
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
        if pattern.search(norm):
            return catalog.scope_aliases[alias]
    return None


__all__ = [
    "APPROVED_VIEW_DEFINITIONS",
    "BANKING_FORMULAS",
    "CATALOG_VERSION",
    "SemanticCatalog",
    "SemanticColumn",
    "SemanticCompany",
    "SemanticIndustry",
    "SemanticMetric",
    "SemanticPeriod",
    "SemanticRelationship",
    "SemanticScopeGroup",
    "SemanticView",
    "TELECOM_FORMULAS",
    "build_semantic_catalog",
    "extract_out_of_coverage_periods",
    "infer_industry_from_catalog",
    "resolve_companies_from_text",
    "resolve_metrics_from_text",
    "resolve_periods_from_text",
    "resolve_scope_group_from_text",
]
