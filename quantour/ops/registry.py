"""Centralized authoritative provider catalog unifying Market, Corporate, and Regulatory adapters."""

from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantour.corporate.registry import get_corporate_registry
from quantour.market.registry import get_instrument_registry
from quantour.ops.config import QuantourOpsConfig, load_ops_config
from quantour.regulatory.registry import get_regulatory_registry


class ProviderCatalogEntry(BaseModel):
    """Normalized operational definition for one Quantour acquisition provider."""

    model_config = ConfigDict(extra="ignore")

    provider_id: str
    display_name: str
    description: str
    domain: Literal["market", "corporate", "regulatory"]
    data_categories: list[str]
    supported_operations: list[str]
    unsupported_operations: list[str] = Field(default_factory=list)
    supported_instruments: list[str] = Field(default_factory=list)
    supported_entities: list[str] = Field(default_factory=list)
    supported_series: list[str] = Field(default_factory=list)
    supported_intervals: list[str] = Field(default_factory=list)
    historical_coverage_note: str
    publication_cadence: str
    expected_availability: str
    auth_requirements: str
    source_urls: list[str] = Field(default_factory=list)
    allowed_hosts: list[str] = Field(default_factory=list)
    rate_limit_rps: float = 1.0
    timeout_seconds: float = 25.0
    max_retries: int = 3
    cache_policy: str
    retention_policy: str
    source_attribution: str
    redistribution_metadata: dict[str, Any] = Field(default_factory=dict)
    local_available: bool = True
    hosted_eligible: bool = False
    enabled: bool = True
    health_status: str = "unknown"
    status_note: str | None = None


def build_provider_catalog(
    ops_config: QuantourOpsConfig | None = None,
) -> dict[str, ProviderCatalogEntry]:
    """Assemble the unified provider registry directly from existing Parts 1-3 registries."""
    cfg = ops_config or load_ops_config()
    enabled_set = set(cfg.enabled_providers)
    disabled_set = set(cfg.disabled_providers)
    catalog: dict[str, ProviderCatalogEntry] = {}

    # 1. Part 1 Market provider
    inst_reg = get_instrument_registry()
    instruments = sorted(inst_reg.symbols())
    ym_id = "yahoo_finance_market"
    catalog[ym_id] = ProviderCatalogEntry(
        provider_id=ym_id,
        display_name="Yahoo Finance Market Watch",
        description="Local-only intraday/daily OHLCV candles, watchlist quotes, and WebSocket ticks via yfinance.",
        domain="market",
        data_categories=["market_quotes", "market_candles", "market_backfill", "market_stream"],
        supported_operations=["quotes", "candles", "indicators", "backfill", "stream", "health"],
        unsupported_operations=["hosted_redistribution", "official_benchmark_reference"],
        supported_instruments=instruments,
        supported_intervals=["1m", "2m", "5m", "15m", "30m", "60m", "1d", "1wk", "1mo"],
        historical_coverage_note="1m up to ~7-30 days; 5m-60m up to 60 days; 1d/1wk/1mo multi-year backfill.",
        publication_cadence="intraday_streaming_and_eod_finalization",
        expected_availability="best_effort_local_research_only",
        auth_requirements="none_unauthenticated_yfinance",
        source_urls=["https://finance.yahoo.com", "https://query1.finance.yahoo.com"],
        allowed_hosts=["finance.yahoo.com", "query1.finance.yahoo.com", "query2.finance.yahoo.com"],
        rate_limit_rps=0.5,
        timeout_seconds=15.0,
        max_retries=2,
        cache_policy="ttl_120s_quotes_and_parquet_duckdb",
        retention_policy=f"ticks_{cfg.retention.raw_ticks_days}d_intraday_{cfg.retention.intraday_candles_days}d",
        source_attribution="Yahoo Finance (indicative market prices; local research only)",
        redistribution_metadata={"restricted": True, "redistribution_verified": False, "public_export_allowed": False},
        local_available=True,
        hosted_eligible=False,
        enabled=(ym_id in enabled_set) and (ym_id not in disabled_set),
        health_status="configured" if (ym_id in enabled_set and ym_id not in disabled_set) else "disabled",
    )

    # 2. Part 2 Corporate providers (single-sourced from quantour/corporate/providers.yaml + entities.yaml)
    corp_reg = get_corporate_registry()
    corp_entities = sorted(e.entity_id for e in corp_reg.entities())
    sec_ua = os.environ.get("QUANTOUR_SEC_USER_AGENT", "").strip()
    for pid, spec in corp_reg.providers.items():
        caps = dict(spec.supported_capabilities)
        ops = [k for k, v in caps.items() if v in {"supported", "partial", "manual_import_only"}]
        unops = [k for k, v in caps.items() if v in {"unsupported", "blocked_403"}]
        if pid == "sec_edgar":
            status = "configured" if "@" in sec_ua else "unconfigured"
            note = "QUANTOUR_SEC_USER_AGENT email header required." if "@" not in sec_ua else spec.notes
        elif pid == "bse_corporate":
            status = "blocked"
            note = spec.notes or "BSE WAF returns HTTP 403 to automated scraping; use manual import workflow."
        else:
            status = "configured"
            note = spec.notes
        is_enabled = bool(spec.enabled) and (pid not in disabled_set) and (pid in enabled_set or pid == "bse_corporate")
        catalog[pid] = ProviderCatalogEntry(
            provider_id=pid,
            display_name=spec.display_name,
            description=f"{spec.official_source} ({', '.join(spec.acquisition_methods[:3])}).",
            domain="corporate",
            data_categories=list(spec.acquisition_methods),
            supported_operations=ops or list(spec.acquisition_methods),
            unsupported_operations=unops,
            supported_entities=corp_entities,
            historical_coverage_note=spec.historical_coverage or "Multi-quarter corporate filings",
            publication_cadence="event_driven_and_quarterly_results",
            expected_availability="automated_exchange_and_ir" if pid != "bse_corporate" else "manual_import_only",
            auth_requirements="sec_user_agent_email" if spec.auth_required else "none",
            source_urls=list(spec.allowed_hosts),
            allowed_hosts=list(spec.allowed_hosts),
            rate_limit_rps=float(spec.rate_limit_rps),
            timeout_seconds=float(spec.timeout_seconds),
            max_retries=int(spec.max_retries),
            cache_policy="checksum_verified_dedup",
            retention_policy="preserve_source_lineage_and_revisions",
            source_attribution=spec.source_attribution,
            redistribution_metadata={
                "restricted": bool(spec.restricted),
                "redistribution_verified": bool(spec.redistribution_verified),
                "deployment_eligible": bool(spec.deployment_eligible),
                "license_class": spec.license_class,
            },
            local_available=True,
            hosted_eligible=bool(spec.deployment_eligible),
            enabled=is_enabled,
            health_status="disabled" if not is_enabled else status,
            status_note=note,
        )

    # 3. Part 3 Regulatory providers (single-sourced from quantour/regulatory/registry.py + series_registry.yaml)
    reg_registry = get_regulatory_registry()
    series_by_provider: dict[str, list[str]] = {}
    cats_by_provider: dict[str, set[str]] = {}
    hosts_by_provider: dict[str, set[str]] = {}
    cadence_by_provider: dict[str, set[str]] = {}
    for sspec in reg_registry.list_series():
        series_by_provider.setdefault(sspec.provider_id, []).append(sspec.series_id)
        cats_by_provider.setdefault(sspec.provider_id, set()).add(sspec.category)
        cadence_by_provider.setdefault(sspec.provider_id, set()).add(sspec.expected_publication_frequency)
        if sspec.source_url:
            from urllib.parse import urlparse
            h = (urlparse(sspec.source_url).hostname or "").lower()
            if h:
                hosts_by_provider.setdefault(sspec.provider_id, set()).add(h)

    reg_specs = list(reg_registry.static_provider_specs()) + [reg_registry.provider_health("fbil_reference_rate")]
    for phealth in reg_specs:
        pid = phealth.provider_id
        s_list = sorted(series_by_provider.get(pid, []))
        cats = sorted(cats_by_provider.get(pid, set())) or list(phealth.supported_categories)
        hosts = sorted(hosts_by_provider.get(pid, set())) or (["www.fbil.org.in"] if pid == "fbil_reference_rate" else ["www.rbi.org.in"])
        cadence = ", ".join(sorted(cadence_by_provider.get(pid, set()))) or "periodic"
        raw_status = str(phealth.status)
        if raw_status == "blocked":
            ops = ["manual_import", "health"]
            unops = ["automated_scraping"]
        else:
            ops = list(phealth.acquisition_methods) + ["health"]
            unops = []
        is_enabled = (pid in enabled_set) and (pid not in disabled_set)
        if pid == "fbil_reference_rate":
            is_enabled = False
        catalog[pid] = ProviderCatalogEntry(
            provider_id=pid,
            display_name=phealth.display_name,
            description=phealth.limitations or f"{phealth.official_source} ({', '.join(phealth.acquisition_methods)})",
            domain="regulatory",
            data_categories=cats,
            supported_operations=ops,
            unsupported_operations=unops,
            supported_series=s_list,
            historical_coverage_note=f"Covers {len(s_list)} registered regulatory/macro series.",
            publication_cadence=cadence,
            expected_availability="official_portal" if raw_status != "blocked" else "blocked_use_rbi_mirror_or_manual",
            auth_requirements="none_public_portal" if raw_status != "blocked" else "captcha_protected_manual_import_only",
            source_urls=hosts,
            allowed_hosts=hosts,
            rate_limit_rps=0.5,
            timeout_seconds=45.0,
            max_retries=3,
            cache_policy="checksum_verified_raw_plus_duckdb_revisions",
            retention_policy="preserve_all_official_observations_and_revisions",
            source_attribution=phealth.official_source,
            redistribution_metadata={"restricted": False, "redistribution_verified": True, "public_export_allowed": True},
            local_available=True,
            hosted_eligible=True,
            enabled=is_enabled,
            health_status="blocked" if raw_status == "blocked" else ("disabled" if not is_enabled else "configured"),
            status_note=phealth.limitations,
        )

    return catalog
