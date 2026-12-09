"""Configuration-driven Unified Regulatory Series Registry."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from quantour.regulatory.models import RegulatoryProviderHealth, RegulatorySeriesSpec

_REGISTRY_YAML = Path(__file__).with_name("series_registry.yaml")


class RegulatoryRegistry:
    """Lookup & metadata registry loaded cleanly from `series_registry.yaml`."""

    def __init__(self, yaml_path: Path | None = None) -> None:
        self.yaml_path = yaml_path or _REGISTRY_YAML
        payload = yaml.safe_load(self.yaml_path.read_text(encoding="utf-8")) or {}
        defaults: dict[str, Any] = payload.get("defaults") or {}
        self._series: dict[str, RegulatorySeriesSpec] = {}
        for item in payload.get("series") or []:
            merged = {**defaults, **item}
            spec = RegulatorySeriesSpec.model_validate(merged)
            self._series[spec.series_id] = spec

    def list_series(
        self,
        *,
        category: str | None = None,
        provider_id: str | None = None,
        frequency: str | None = None,
    ) -> list[RegulatorySeriesSpec]:
        out = list(self._series.values())
        if category:
            out = [s for s in out if s.category == category]
        if provider_id:
            out = [s for s in out if s.provider_id == provider_id]
        if frequency:
            out = [s for s in out if s.observation_frequency == frequency]
        return out

    def get(self, series_id: str) -> RegulatorySeriesSpec | None:
        return self._series.get(series_id)

    def require(self, series_id: str) -> RegulatorySeriesSpec:
        spec = self._series.get(series_id)
        if spec is None:
            raise KeyError(f"Unknown regulatory series: {series_id!r}")
        return spec

    def categories(self) -> list[str]:
        return sorted({s.category for s in self._series.values()})

    def children_of(self, parent_series_id: str) -> list[RegulatorySeriesSpec]:
        return [s for s in self._series.values() if s.hierarchy_parent_id == parent_series_id]

    def static_provider_specs(self) -> list[RegulatoryProviderHealth]:
        return [
            RegulatoryProviderHealth(
                provider_id="rbi_fx",
                display_name="RBI Reference Rate Archive / HBS Table 223 (FBIL benchmark)",
                official_source="Reserve Bank of India / FBIL",
                status="operational",
                acquisition_methods=["asp_net_postback_html_table", "rbi_hbs_xlsx"],
                supported_categories=["fx"],
                limitations="FBIL direct portal (fbil.org.in) is JS SPA gated by Google reCAPTCHA and is never scraped/bypassed; RBI publishes FBIL reference rates via ReferenceRateArchive.aspx (Apr 2022-present) and HBS Table 223.",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_policy",
                display_name="RBI Monetary Policy Rates, MPC Statements & Minutes",
                official_source="Reserve Bank of India",
                status="operational",
                acquisition_methods=["rbi_hbs_xlsx", "rbi_wss_xlsx", "rbi_annualpolicy_html"],
                supported_categories=["monetary_policy"],
                limitations="HBS Table 40 covers 2008-Jul 2026 effective rate changes; WSS Table 5 and Annualpolicy/MPC press releases extend through current month.",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_liquidity",
                display_name="RBI Money Market Operations, Call Rates & OMO",
                official_source="Reserve Bank of India",
                status="operational",
                acquisition_methods=["rbi_press_release_archive", "rbi_hbs_xlsx", "rbi_wss_xlsx"],
                supported_categories=["liquidity", "money_market"],
                limitations="Daily MMO press releases provide granular LAF/SDF/MSF/VRR/TREPS/WACR operations; HBS Tables 174, 175, 225 supply multi-year historical series.",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_yields",
                display_name="RBI Government Securities Yields & T-Bill Auctions",
                official_source="Reserve Bank of India / FBIL",
                status="operational",
                acquisition_methods=["rbi_hbs_xlsx", "rbi_wss_xlsx", "rbi_press_release_auctions"],
                supported_categories=["yields"],
                limitations="WSS Table 5 publishes weekly 91D/182D/364D T-Bill primary & 10Y FBIL par yield; HBS Table 178 provides month-end SGL G-Sec yields across 1Y-30Y maturities.",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_banking",
                display_name="RBI Banking System Aggregates, Money Stock & FX Reserves",
                official_source="Reserve Bank of India",
                status="operational",
                acquisition_methods=["rbi_wss_xlsx", "rbi_hbs_xlsx"],
                supported_categories=["banking_system", "monetary_aggregates"],
                limitations="WSS tables publish fortnightly/weekly SCB aggregates, FX reserves, M0, and M3; HBS Tables 165, 166, 167, 215 extend history back >=5 years.",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_sectoral",
                display_name="RBI Sectoral Deployment of Bank Credit (SIBC & HBS)",
                official_source="Reserve Bank of India",
                status="operational",
                acquisition_methods=["rbi_sibc_xlsx", "rbi_hbs_xlsx"],
                supported_categories=["sectoral_credit"],
                limitations="Covers surveyed selected SCBs (parent->child hierarchy preserved; never sum parent + child sectors or infer specific telco borrowing from system telecom credit).",
            ),
            RegulatoryProviderHealth(
                provider_id="rbi_macro",
                display_name="Additional Official Macro Indicators (CPI, WPI, IIP, GDP, Trade)",
                official_source="MoSPI / DPIIT / DGCI&S (republished via RBI HBS)",
                status="operational",
                acquisition_methods=["rbi_hbs_xlsx"],
                supported_categories=["macro_context"],
                limitations="Annual Handbook of Statistics lags latest monthly macro releases until July annual release unless imported directly.",
            ),
            RegulatoryProviderHealth(
                provider_id="trai_monthly",
                display_name="TRAI Monthly Telecom Subscription Press Releases",
                official_source="Telecom Regulatory Authority of India (TRAI)",
                status="operational",
                acquisition_methods=["trai_report_portal_pdf"],
                supported_categories=["telecom_regulatory"],
                limitations="PDF extraction from monthly press releases; includes explicit methodology tags for 2025 FWA split and Dec 2025 Airtel M2M consolidation.",
            ),
            RegulatoryProviderHealth(
                provider_id="trai_qpir",
                display_name="TRAI Quarterly Performance Indicators Reports (QPIR)",
                official_source="Telecom Regulatory Authority of India (TRAI)",
                status="operational",
                acquisition_methods=["trai_qpir_portal_pdf"],
                supported_categories=["telecom_regulatory"],
                limitations="Quarterly financial indicators (Gross Revenue, AGR, regulatory ARPU) reflect national sector aggregates and remain separated from company-reported IR financials.",
            ),
            RegulatoryProviderHealth(
                provider_id="manual_regulatory_import",
                display_name="Authorized Offline Regulatory CSV / JSON / XLSX Import",
                official_source="User-provided official regulatory exports",
                status="manual_only",
                acquisition_methods=["local_cli_import", "local_api_import"],
                supported_categories=[
                    "fx",
                    "monetary_policy",
                    "liquidity",
                    "money_market",
                    "yields",
                    "banking_system",
                    "sectoral_credit",
                    "monetary_aggregates",
                    "macro_context",
                    "telecom_regulatory",
                ],
                limitations="Fallback ingestion workflow for custom or passwordless official CSV/XLSX/JSON exports.",
            ),
        ]

    def provider_health(self, provider_id: str) -> RegulatoryProviderHealth:
        """Return structured provider health & honest capability limitations for a provider ID."""
        by_id = {spec.provider_id: spec for spec in self.static_provider_specs()}
        if provider_id in by_id:
            return by_id[provider_id]
        if provider_id == "rbi_wss" and "rbi_banking" in by_id:
            return by_id["rbi_banking"].model_copy(update={"provider_id": "rbi_wss"})
        if provider_id == "fbil_reference_rate":
            return RegulatoryProviderHealth(
                provider_id="fbil_reference_rate",
                display_name="FBIL Official Benchmark Portal",
                official_source="Financial Benchmarks India Private Limited (FBIL)",
                status="blocked",
                acquisition_methods=["rbi_reference_archive_mirror", "local_manual_import"],
                supported_categories=["fx", "yields"],
                limitations=(
                    "Direct fbil.org.in portal is a client-rendered SPA protected by Google reCAPTCHA and is never scraped or bypassed; "
                    "official FBIL rates are acquired via RBI ReferenceRateArchive.aspx, HBS Table 223, WSS Table 5, or authorized manual CSV/JSON import."
                ),
            )
        return RegulatoryProviderHealth(
            provider_id=provider_id,
            display_name=provider_id,
            official_source="Registered Regulatory Provider",
            status="operational",
            supported_categories=sorted({s.category for s in self._series.values() if s.provider_id == provider_id}),
        )


@lru_cache(maxsize=1)
def get_regulatory_registry() -> RegulatoryRegistry:
    return RegulatoryRegistry()
