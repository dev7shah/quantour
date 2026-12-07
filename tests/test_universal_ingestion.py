"""Focused tests for Phase 9.6 universal ingestion, reconciliation, licensing, and promotion."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from datetime import datetime
from pathlib import Path
from threading import Event

import duckdb
import pytest
import yaml

from quantour.cli import main as cli_main
from quantour.core.database import QuantourDatabase, VIEW_DDLS
from quantour.core.models import ObservationRecord
from quantour.industries.banking import BankingAdapter
from quantour.industries.registry import get_adapter
from quantour.ingestion.licensing import audit_repository_licensing, check_deployment_eligibility
from quantour.ingestion.promotion import approve_observations, promote_observations, recover_pending_promotions
from quantour.ingestion.reconciler import reconcile_staged_observations
from quantour.ingestion.registry import DEFAULT_COMPANY_REGISTRY_PATH, DEFAULT_METRIC_MAPPINGS_PATH, load_ingestion_registry
from quantour.ingestion.staging import IngestionLedger, normalise_batch, stage_provider_acquisition
from quantour.providers.cache import Acquisition, Artifact, HttpTransport, ProviderCache
from quantour.providers.edgar import EdgarProvider
from quantour.providers.nse import NseXbrlProvider


def _make_acq(
    *,
    provider: str,
    entity: str,
    records: list[dict],
    sha: str,
    dataset: str = "facts",
    restricted: bool = False,
    review_status: str = "verified",
    url: str = "https://example.org/filing.json",
) -> Acquisition:
    return Acquisition(
        provider=provider,
        dataset=dataset,
        entity=entity,
        artifacts=(
            Artifact(
                source_url=url,
                sha256=sha,
                retrieved_at="2026-12-03T00:00:00+00:00",
                path=None,
                cache_status="cached",
            ),
        ),
        records=records,
        restricted=restricted,
        review_status=review_status,
    )


def _apple_response(*, include_older: bool = False) -> bytes:
    facts = [{"val": 380_000_000_000, "end": "2025-12-27", "filed": "2026-01-30",
              "accn": "0000320193-26-000006", "form": "10-Q"}]
    if include_older:
        facts.append({"val": 360_000_000_000, "end": "2025-06-28", "filed": "2025-08-01",
                      "accn": "0000320193-25-000073", "form": "10-Q"})
    return json.dumps({"cik": 320193, "entityName": "Apple Inc.",
                       "facts": {"us-gaap": {"Assets": {"units": {"USD": facts}}}}}).encode()


def _seed_apple_cache(cache: ProviderCache) -> None:
    cache.acquire("edgar", {"cik": "0000320193", "dataset": "facts"},
                  "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json", _apple_response, json.loads)


def _load_tracked_csv_observations(
    csv_paths: list[Path],
    *,
    predicate=None,
) -> list[ObservationRecord]:
    obs_fields = fields(ObservationRecord)
    observations: list[ObservationRecord] = []
    for path in csv_paths:
        with path.open(encoding="utf-8") as file:
            for row in csv.DictReader(file):
                if predicate is not None and not predicate(row):
                    continue
                data = {field.name: row[field.name] or None for field in obs_fields}
                for name in ("canonical_value", "confidence_score", "transformation_factor"):
                    data[name] = float(data[name]) if data[name] is not None else None
                data["source_page_number"] = int(data["source_page_number"]) if data["source_page_number"] else None
                data["ingested_at"] = datetime.fromisoformat(data["ingested_at"])
                observations.append(ObservationRecord(**data))
    return observations


def _init_banking_warehouse(path: Path, *, load_hdfc_baseline: bool = False) -> None:
    adapter = BankingAdapter()
    with QuantourDatabase(path) as db:
        db.initialize_schema()
        db.upsert_industries([adapter.get_industry()])
        db.upsert_companies(adapter.get_companies())
        db.upsert_periods(adapter.get_periods())
        db.upsert_metrics(adapter.get_metrics())
        if load_hdfc_baseline:
            db.upsert_sources(adapter.get_sources())
            observations = _load_tracked_csv_observations(
                [Path("data/processed/banking_cleaned_observations.csv")],
                predicate=lambda row: (
                    row["company_id"] == "hdfc"
                    and row["period_id"] == "2026-Q3"
                    and row["reporting_scope"] == "hdfc_standalone"
                ),
            )
            db.upsert_observations(observations)


def _seed_hdfc_xbrl_catalog_and_xml(base: Path) -> tuple[Path, Path, str]:
    """Build a self-contained HDFC Q2 FY27 standalone XBRL instance + CSV catalog from tracked CSV values."""
    base.mkdir(parents=True, exist_ok=True)
    raw_by_metric: dict[str, str] = {}
    with Path("data/processed/banking_cleaned_observations.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if (
                row["company_id"] == "hdfc"
                and row["period_id"] == "2026-Q3"
                and row["reporting_scope"] == "hdfc_standalone"
                and row["source_id"] == "hdfc_xbrl_standalone_2026_q3"
            ):
                raw_by_metric[row["metric_id"]] = row["raw_value"]

    tag_map = [
        ("InterestEarned", "interest_income", "c_dur", "u_inr"),
        ("InterestExpended", "interest_expense", "c_dur", "u_inr"),
        ("ProfitLossForThePeriod", "profit_after_tax", "c_dur", "u_inr"),
        ("OperatingProfitBeforeProvisionAndContingencies", "operating_profit", "c_dur", "u_inr"),
        ("GrossNonPerformingAssets", "gross_npa", "c_dur", "u_inr"),
        ("Deposits", "deposits", "c_inst", "u_inr"),
        ("Advances", "advances", "c_inst", "u_inr"),
        ("Assets", "total_assets", "c_inst", "u_inr"),
        ("PercentageOfGrossNpa", "gross_npa_ratio", "c_dur", "u_pure"),
        ("PercentageOfNpa", "net_npa_ratio", "c_dur", "u_pure"),
    ]
    facts_xml = "\n".join(
        f'  <sebi:{tag} contextRef="{ctx}" unitRef="{unit}" decimals="0">{raw_by_metric[mid]}</sebi:{tag}>'
        for tag, mid, ctx, unit in tag_map
    )
    xml_bytes = f"""<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
            xmlns:sebi="http://www.sebi.gov.in/xbrl/2025-01-31/in-capmkt">
  <xbrli:context id="c_dur">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">HDFCBANK</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:context id="c_inst">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">HDFCBANK</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="u_inr"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
  <xbrli:unit id="u_pure"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>
  <sebi:Symbol contextRef="c_dur">HDFCBANK</sebi:Symbol>
  <sebi:NatureOfReportStandaloneConsolidated contextRef="c_dur">Standalone</sebi:NatureOfReportStandaloneConsolidated>
{facts_xml}
</xbrli:xbrl>
""".encode("utf-8")
    xml_path = base / "hdfc_2026-Q3_standalone.xml"
    xml_path.write_bytes(xml_bytes)
    digest = hashlib.sha256(xml_bytes).hexdigest()

    catalog_path = base / "nse_catalog.csv"
    with catalog_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "source_id",
                "industry_id",
                "company_id",
                "period_id",
                "source_type",
                "publisher",
                "title",
                "document_url",
                "landing_page_url",
                "publication_date",
                "local_path",
                "sha256_checksum",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "source_id": "hdfc_xbrl_standalone_2026_q3",
                "industry_id": "banking",
                "company_id": "hdfc",
                "period_id": "2026-Q3",
                "source_type": "nse_xbrl_filing",
                "publisher": "NSE India / HDFC Bank Limited",
                "title": "HDFC Bank Q2 FY27 Standalone SEBI Reg 33 XBRL (Sep 2026)",
                "document_url": "https://nsearchives.nseindia.in/corporate/xbrl/INTEGRATED_FILING_BANKING_1740912_17102026054806_WEB.xml",
                "landing_page_url": "https://www.nseindia.com/companies-listing/corporate-integrated-filing",
                "publication_date": "2026-10-17",
                "local_path": str(xml_path),
                "sha256_checksum": digest,
            }
        )
        writer.writerow(
            {
                "source_id": "hdfc_xbrl_consolidated_2026_q3",
                "industry_id": "banking",
                "company_id": "hdfc",
                "period_id": "2026-Q3",
                "source_type": "nse_xbrl_filing",
                "publisher": "NSE India / HDFC Bank Limited",
                "title": "HDFC Bank Q2 FY27 Consolidated SEBI Reg 33 XBRL (Sep 2026)",
                "document_url": "https://nsearchives.nseindia.in/corporate/xbrl/INTEGRATED_FILING_BANKING_1740913_17102026054806_WEB.xml",
                "landing_page_url": "https://www.nseindia.com/companies-listing/corporate-integrated-filing",
                "publication_date": "2026-10-17",
                "local_path": "",
                "sha256_checksum": "",
            }
        )
    return catalog_path, xml_path, digest


def _init_legacy_shared_warehouse(path: Path) -> int:
    """Create a pre-9.6 single-PK legacy shared Telecom+Banking warehouse from tracked CSV exports."""
    observations = _load_tracked_csv_observations(
        [
            Path("data/processed/telecom_cleaned_observations.csv"),
            Path("data/processed/telecom_quarantined_observations.csv"),
            Path("data/processed/banking_cleaned_observations.csv"),
            Path("data/processed/banking_quarantined_observations.csv"),
        ]
    )
    adapters = [get_adapter("telecom"), get_adapter("banking")]
    with QuantourDatabase(path) as db:
        db.initialize_schema()
        for adapter in adapters:
            db.upsert_industries([adapter.get_industry()])
            db.upsert_companies(adapter.get_companies())
            db.upsert_periods(adapter.get_periods())
            db.upsert_metrics(adapter.get_metrics())
            db.upsert_sources(adapter.get_sources())
        db.upsert_observations(observations)

        # Downgrade to the authentic pre-9.6 legacy single-PK schema to exercise atomic migration & rollback.
        for view_name, _ in reversed(VIEW_DDLS):
            db.conn.execute(f"DROP VIEW IF EXISTS {view_name}")
        db.conn.execute("DROP TABLE IF EXISTS ingestion_observation_context")
        db.conn.execute("DROP TABLE IF EXISTS entity_fiscal_periods")
        db.conn.execute("CREATE TEMP TABLE _bak_metrics AS SELECT * FROM metrics")
        db.conn.execute("CREATE TEMP TABLE _bak_observations AS SELECT * FROM observations")
        db.conn.execute("DROP TABLE observations")
        db.conn.execute("DROP TABLE metrics")
        db.conn.execute(
            """
            CREATE TABLE metrics (
                metric_id VARCHAR PRIMARY KEY,
                industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
                metric_name VARCHAR NOT NULL,
                category VARCHAR NOT NULL,
                canonical_unit VARCHAR NOT NULL,
                aggregation_method VARCHAR NOT NULL,
                comparability_notes VARCHAR NOT NULL,
                expected_min DOUBLE,
                expected_max DOUBLE
            )
            """
        )
        db.conn.execute("INSERT INTO metrics SELECT * FROM _bak_metrics")
        db.conn.execute(
            """
            CREATE TABLE observations (
                observation_id VARCHAR PRIMARY KEY,
                industry_id VARCHAR NOT NULL REFERENCES industries(industry_id),
                company_id VARCHAR NOT NULL REFERENCES companies(company_id),
                period_id VARCHAR NOT NULL REFERENCES reporting_periods(period_id),
                metric_id VARCHAR NOT NULL REFERENCES metrics(metric_id),
                source_id VARCHAR NOT NULL REFERENCES sources(source_id),
                raw_value VARCHAR,
                raw_unit VARCHAR,
                canonical_value DOUBLE,
                canonical_unit VARCHAR NOT NULL,
                reporting_scope VARCHAR NOT NULL,
                scope_group VARCHAR NOT NULL,
                accounting_standard VARCHAR NOT NULL,
                extraction_method VARCHAR NOT NULL,
                source_page_number INTEGER,
                evidence_snippet VARCHAR,
                confidence_score DOUBLE NOT NULL,
                review_status VARCHAR NOT NULL,
                review_reason VARCHAR,
                ingested_at TIMESTAMP NOT NULL,
                null_reason_type VARCHAR,
                transformation_factor DOUBLE,
                transformation_note VARCHAR,
                validation_status VARCHAR DEFAULT 'pending'
            )
            """
        )
        db.conn.execute("INSERT INTO observations SELECT * FROM _bak_observations")
        db.conn.execute(
            """
            CREATE OR REPLACE VIEW v_observation_audit AS
            SELECT
                o.observation_id, o.industry_id, c.company_name, o.company_id, o.period_id,
                p.fiscal_period_code, p.period_end_date, m.metric_name, o.metric_id,
                o.canonical_value, o.canonical_unit, o.raw_value, o.raw_unit,
                o.transformation_factor, o.transformation_note, o.null_reason_type,
                o.reporting_scope, o.scope_group, o.accounting_standard, o.extraction_method,
                o.confidence_score, o.review_status, o.validation_status, o.review_reason,
                s.source_id, s.source_type, s.title AS source_title, s.document_url,
                o.source_page_number, o.evidence_snippet, o.ingested_at
            FROM observations o
            JOIN companies c ON o.company_id = c.company_id
            JOIN reporting_periods p ON o.period_id = p.period_id
            JOIN metrics m ON o.metric_id = m.metric_id
            JOIN sources s ON o.source_id = s.source_id
            """
        )
        for view_name, view_sql in VIEW_DDLS:
            if view_name not in {"v_observation_audit", "v_analytics_observations"}:
                db.conn.execute(view_sql)
            elif view_name == "v_analytics_observations":
                db.conn.execute(
                    """
                    CREATE OR REPLACE VIEW v_analytics_observations AS
                    WITH period_calendar AS (
                        SELECT period_id, period_start_date, fiscal_year, duration_days,
                               DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
                        FROM reporting_periods
                    )
                    SELECT v.*, i.default_currency, m.aggregation_method, m.category AS metric_category,
                           pc.period_start_date, pc.fiscal_year, pc.duration_days, pc.period_seq,
                           c.default_reporting_scope, c.parent_company,
                           s.publisher, s.publication_date, s.sha256_checksum, s.landing_page_url
                    FROM v_valid_observations v
                    JOIN industries i ON v.industry_id = i.industry_id
                    JOIN metrics m ON v.industry_id = m.industry_id AND v.metric_id = m.metric_id
                    JOIN period_calendar pc ON v.period_id = pc.period_id
                    JOIN companies c ON v.company_id = c.company_id
                    JOIN sources s ON v.source_id = s.source_id
                    """
                )
    return len(observations)


def test_metric_mapping_blocks_ambiguous_unmapped_ytd_and_units(tmp_path: Path) -> None:
    reg = load_ingestion_registry()
    # 1) EDGAR: quarterly flow succeeds, 9M YTD cumulative fails duration check,
    # ambiguous 'Revenues' blocked, unknown concept blocked, unit mismatch blocked.
    edgar_acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha="sha_map_1",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "RevenueFromContractWithCustomerExcludingAssessedTax",
                "value": 109417000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_start": "2026-03-29",
                "period_end": "2026-06-27",
                "period_type": "duration",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3.htm",
            },
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "RevenueFromContractWithCustomerExcludingAssessedTax",
                "value": 364357000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_start": "2025-09-28",
                "period_end": "2026-06-27",  # 273-day YTD cumulative!
                "period_type": "duration",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
            },
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Revenues",  # Ambiguous rule
                "value": 109417000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_start": "2026-03-29",
                "period_end": "2026-06-27",
                "period_type": "duration",
            },
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "UnmappedExperimentalTag",
                "value": 42.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
            },
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266.0,
                "unit": "INR",  # Unit mismatch against USD rule!
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
            },
        ],
    )
    rows, _ = normalise_batch(edgar_acq.records, acquisition=edgar_acq, registry=reg)
    statuses = [(r["raw_concept"], r["normalisation_status"], r["canonical_value"]) for r in rows]
    assert statuses[0] == ("RevenueFromContractWithCustomerExcludingAssessedTax", "mapped", pytest.approx(109417.0))
    assert statuses[1][1] == "blocked_duration"
    assert statuses[2][1] == "blocked_ambiguous"
    assert statuses[3][1] == "blocked_unmapped"
    assert statuses[4][1] == "blocked_unit"

    # 2) HDFC NSE: ReturnOnAssets & CET1Ratio are company-overridden as ambiguous for HDFC,
    # and consolidated GrossNonPerformingAssets is scope-overridden as ambiguous.
    nse_acq = _make_acq(
        provider="nse",
        entity="hdfc",
        sha="sha_hdfc_ambig",
        restricted=True,
        records=[
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "ReturnOnAssets",
                "value": 0.0045,
                "unit": "xbrli:pure",
                "scope": "standalone",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {},
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "GrossNonPerformingAssets",
                "value": 0.0,
                "unit": "iso4217:INR",
                "scope": "consolidated",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {},
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 1234500000.0,
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {"SegmentAxis": "RetailBanking"},  # Dimensional segment excluded!
            },
        ],
    )
    hdfc_rows, _ = normalise_batch(nse_acq.records, acquisition=nse_acq, registry=reg)
    assert [r["normalisation_status"] for r in hdfc_rows] == [
        "blocked_ambiguous",
        "blocked_ambiguous",
        "blocked_ambiguous",
    ]


def test_scope_incompatibility_and_cross_source_reconciliation_paths(tmp_path: Path) -> None:
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")

    # Stage HDFC standalone primary NSE (InterestEarned = 83,426.6 Cr) + consolidated NSE (89,000 Cr),
    # plus matching secondary PR for 2026-Q3 (83,427.0 Cr -> within 0.2% tol),
    # plus conflicting secondary PR for 2026-Q2 (79,000 vs primary 80,000 -> ~1.25% -> primary wins),
    # plus massive unresolved conflict for 2026-Q1 (90,000 vs 70,000 -> >10% cap -> quarantined).
    acq_primary = _make_acq(
        provider="nse",
        entity="hdfc",
        sha="sha_hdfc_pri",
        restricted=True,  # Statutory NSE internal
        records=[
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 834266000000.0,
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-10-17",
                "source_id": "hdfc_xbrl_standalone_2026_q3",
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 890000000000.0,
                "unit": "iso4217:INR",
                "scope": "consolidated",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-10-17",
                "source_id": "hdfc_xbrl_consolidated_2026_q3",
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 800000000000.0,
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-04-01",
                "period_end": "2026-06-30",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-07-18",
                "source_id": "hdfc_xbrl_standalone_2026_q2",
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 700000000000.0,
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-01-01",
                "period_end": "2026-03-31",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-04-18",
                "source_id": "hdfc_xbrl_standalone_2026_q1",
            },
        ],
    )
    # Use a secondary issuer_ir-like manual/secondary source via nse mapping at lower precedence (investor_presentation)
    acq_secondary = _make_acq(
        provider="nse",
        entity="hdfc",
        sha="sha_hdfc_sec",
        restricted=False,
        records=[
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 834270000000.0,  # +0.4 Cr -> within tol_abs=0.5 Cr
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-07-01",
                "period_end": "2026-09-30",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-10-17",
                "source_id": "hdfc_ppt_2026_q3",
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 790000000000.0,  # 1.25% diff vs 80,000 Cr -> primary wins
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-04-01",
                "period_end": "2026-06-30",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-07-18",
                "source_id": "hdfc_ppt_2026_q2",
            },
            {
                "entity_id": "HDFC",
                "taxonomy": "in-gaap-banking",
                "metric": "InterestEarned",
                "value": 900000000000.0,  # 28% conflict -> quarantined!
                "unit": "iso4217:INR",
                "scope": "standalone",
                "period_start": "2026-01-01",
                "period_end": "2026-03-31",
                "period_type": "duration",
                "dimensions": {},
                "filed_at": "2026-04-18",
                "source_id": "hdfc_ppt_2026_q1",
            },
        ],
    )
    stage_provider_acquisition(ledger, acq_primary, reg, source_key="nse:hdfc:pri")
    stage_provider_acquisition(ledger, acq_secondary, reg, source_key="nse:hdfc:sec")
    # Adjust secondary source_type to 'investor_presentation' in ledger to emulate multi-source precedence
    with ledger.connect() as conn:
        conn.execute(
            "UPDATE staged_observations SET source_type = 'investor_presentation' WHERE source_id LIKE 'hdfc_ppt_%'"
        )

    rec = reconcile_staged_observations(
        ledger, reg, company_id="hdfc", allow_restricted_internal=True
    )
    assert rec.reconciled_matches == 1
    assert rec.primary_precedence_wins == 1
    assert rec.quarantined_conflicts >= 2  # both primary and peer Q1 quarantined
    assert any(
        ic["period_id"] == "2026-Q3" and ic["metric_id"] == "interest_income"
        for ic in rec.incompatible_comparisons
    )


def test_multi_provider_agreement_without_authority_is_blocked(tmp_path: Path) -> None:
    """Two restricted yahoo feeds with identical numbers must NEVER self-authorize promotion."""
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")

    y1 = _make_acq(
        provider="yahoo",
        entity="msft",
        sha="sha_y1",
        restricted=True,
        review_status="needs_review",
        records=[
            {
                "entity_id": "MSFT",
                "taxonomy": "yfinance",
                "metric": "TotalAssets",
                "value": 512000000000.0,
                "unit": "USD",
                "scope": "consolidated",
                "period_end": "2026-06-30",
                "period_type": "instant",
                "source_id": "msft_yahoo_feed1",
            }
        ],
    )
    y2 = _make_acq(
        provider="yahoo",
        entity="msft",
        sha="sha_y2",
        restricted=True,
        review_status="needs_review",
        records=[
            {
                "entity_id": "MSFT",
                "taxonomy": "yfinance",
                "metric": "TotalAssets",
                "value": 512000000000.0,  # Exact agreement, but still unofficial!
                "unit": "USD",
                "scope": "consolidated",
                "period_end": "2026-06-30",
                "period_type": "instant",
                "source_id": "msft_yahoo_feed2",
            }
        ],
    )
    stage_provider_acquisition(ledger, y1, reg, source_key="yahoo:msft:f1")
    stage_provider_acquisition(ledger, y2, reg, source_key="yahoo:msft:f2")

    rec = reconcile_staged_observations(ledger, reg, company_id="msft", allow_restricted_internal=True)
    assert rec.restricted_agreement_blocked == 2

    app = approve_observations(ledger, company_id="msft", approver="reviewer")
    assert app.approved_count == 0

    promo = promote_observations(
        ledger,
        reg,
        target_db_path=tmp_path / "wh.duckdb",
        company_id="msft",
    )
    assert promo.inserted_count == 0
    assert promo.blocked_restricted_count >= 2
    assert not (tmp_path / "wh.duckdb").exists()


def test_restatement_version_history_overwrite_guard_and_rollback(tmp_path: Path) -> None:
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")
    wh_db = tmp_path / "warehouse.duckdb"

    # Initial 10-Q filing for AAPL 2026-Q2 Assets = 383,266 M
    v1 = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha="sha_v1",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
            }
        ],
    )
    stage_provider_acquisition(ledger, v1, reg, source_key="edgar:aapl:v1")
    reconcile_staged_observations(ledger, reg, company_id="aapl")

    # Approval required before promotion; dry-run never creates DuckDB.
    pre_promo = promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl", dry_run=True)
    assert pre_promo.blocked_unapproved_count == 1
    assert not wh_db.exists()

    app1 = approve_observations(ledger, company_id="aapl", approver="lead_analyst")
    assert app1.approved_count == 1

    # Simulated mid-transaction failure must roll back cleanly without corrupting DuckDB.
    with pytest.raises(RuntimeError, match="Simulated mid-transaction failure"):
        promote_observations(
            ledger, reg, target_db_path=wh_db, company_id="aapl", simulate_failure_before_commit=True
        )
    con = duckdb.connect(str(wh_db), read_only=True)
    assert con.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 0
    con.close()

    # Live promote succeeds and creates dataset_version!
    p1 = promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl")
    assert p1.inserted_count == 1
    ver1 = p1.post_dataset_version

    # Incremental re-stage of exact same payload skips without reprocessing.
    re_v1 = stage_provider_acquisition(ledger, v1, reg, source_key="edgar:aapl:v1")
    assert re_v1.skipped_unchanged is True

    # Now an amended 10-Q/A arrives on later publication_date restating Assets to 384,000 M!
    v2 = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha="sha_v2_amended",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 384000000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000021",
                "filed_at": "2026-08-18",
            }
        ],
    )
    st2 = stage_provider_acquisition(ledger, v2, reg, source_key="edgar:aapl:v1")
    assert st2.skipped_unchanged is False
    assert st2.revision_seq == 2

    rec2 = reconcile_staged_observations(ledger, reg, company_id="aapl", target_db_path=wh_db)
    assert rec2.restatements_detected == 1

    # Approve without allow_restatement -> blocked!
    assert approve_observations(ledger, company_id="aapl", approver="lead_analyst", allow_restatement=False).approved_count == 0
    # Approve with allow_restatement=True -> approved!
    assert approve_observations(ledger, company_id="aapl", approver="lead_analyst", allow_restatement=True).approved_count == 1

    # Promote without allow_restatement=True must NEVER silently overwrite verified observation!
    blocked_ov = promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl", allow_restatement=False)
    assert blocked_ov.blocked_overwrite_count == 1
    assert blocked_ov.updated_restatement_count == 0

    # Promote with allow_restatement=True preserves old observation in observation_revisions and updates active row!
    p2 = promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl", allow_restatement=True)
    assert p2.updated_restatement_count == 1
    assert p2.post_dataset_version != ver1

    con = duckdb.connect(str(wh_db), read_only=True)
    active = con.execute("SELECT canonical_value FROM observations").fetchall()
    revs = con.execute("SELECT prior_canonical_value FROM observation_revisions").fetchall()
    con.close()
    assert active == [(384000.0,)]
    assert revs == [(383266.0,)]


def test_offline_reproducibility_and_config_only_company_onboarding(tmp_path: Path) -> None:
    """Replay an isolated EDGAR cache and onboard a company using YAML alone."""
    cache = ProviderCache(tmp_path / "cache")
    _seed_apple_cache(cache)
    edgar = EdgarProvider(cache)
    acq1 = edgar.facts("0000320193", concept="Assets", offline=True)
    acq2 = edgar.facts("0000320193", concept="Assets", offline=True)
    assert acq1.artifacts[0].sha256 == acq2.artifacts[0].sha256
    assert acq1.records == acq2.records

    # Config-only onboarding of NVIDIA ('nvda') using existing EDGAR mapping structure without code edits!
    comp_cfg = yaml.safe_load(DEFAULT_COMPANY_REGISTRY_PATH.read_text(encoding="utf-8"))
    comp_cfg["companies"]["nvda"] = {
        "company_id": "nvda",
        "company_name": "NVIDIA Corp",
        "legal_entity_name": "NVIDIA Corporation",
        "ticker": "NVDA",
        "exchange": "NASDAQ",
        "cik": "0001045810",
        "industry_id": "global_technology",
        "accounting_standard": "US-GAAP",
        "fiscal_year_start_month": 2,
        "default_reporting_scope": "nvda_consolidated",
        "scope_group": "us_gaap_consolidated",
        "supported_providers": ["edgar"],
    }
    custom_comp_yaml = tmp_path / "companies.yaml"
    custom_comp_yaml.write_text(yaml.safe_dump(comp_cfg), encoding="utf-8")

    reg = load_ingestion_registry(custom_comp_yaml, DEFAULT_METRIC_MAPPINGS_PATH)
    ledger = IngestionLedger(tmp_path / "nvda_ledger.db")
    nvda_acq = _make_acq(
        provider="edgar",
        entity="0001045810",
        sha="sha_nvda",
        records=[
            {
                "entity_id": "0001045810",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 111601000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_end": "2026-07-26",
                "period_type": "instant",
                "accession": "0001045810-26-000100",
                "filed_at": "2026-08-28",
            }
        ],
    )
    st = stage_provider_acquisition(ledger, nvda_acq, reg)
    assert st.valid_count == 1
    reconcile_staged_observations(ledger, reg, company_id="nvda")
    approve_observations(ledger, company_id="nvda", approver="qa")
    wh = tmp_path / "nvda.duckdb"
    promo = promote_observations(ledger, reg, target_db_path=wh, company_id="nvda")
    assert promo.inserted_count == 1

    # Re-promoting exact same state must be strictly idempotent with identical dataset_version.
    promo_idem = promote_observations(ledger, reg, target_db_path=wh, company_id="nvda")
    assert promo_idem.inserted_count == 0
    assert promo_idem.post_dataset_version == promo.post_dataset_version


def test_licensing_gate_and_repository_audit_and_cli_smoke(tmp_path: Path) -> None:
    ok_pub, _ = check_deployment_eligibility(
        provider="edgar", restricted=False, review_status="verified", validation_status="valid"
    )
    ok_yahoo, msg_y = check_deployment_eligibility(
        provider="yahoo", restricted=True, review_status="verified", validation_status="valid"
    )
    ok_nse_owner, owner_msg = check_deployment_eligibility(
        provider="nse", restricted=True, review_status="verified", validation_status="valid"
    )
    ok_nse_strict, strict_msg = check_deployment_eligibility(
        provider="nse",
        restricted=True,
        review_status="verified",
        validation_status="valid",
        deployment_policy="strict_licensing",
    )
    assert ok_pub is True
    assert ok_yahoo is False and "yfinance" in msg_y
    assert ok_nse_owner is True and "owner_full_data" in owner_msg
    assert ok_nse_strict is False and "LICENSE_BLOCKED" in strict_msg

    audit = audit_repository_licensing(Path("."))
    assert audit.yahoo_tracked_count == 0
    assert audit.cache_ignored_in_git is True
    assert audit.nse_tracked_xbrl_count == 0
    assert audit.nse_history_commit_count >= 1
    assert audit.unresolved_rights_count >= 1
    assert any(f.category == "derived_analytical_artifacts" for f in audit.findings)

    # CLI offline smoke with its own cache and ledger.
    cache_dir = tmp_path / "cache"
    _seed_apple_cache(ProviderCache(cache_dir))
    ledger_p = tmp_path / "cli_ledger.db"
    wh_p = tmp_path / "cli_wh.duckdb"
    assert cli_main(["stage-provider", "--provider", "edgar", "--company", "aapl", "--offline", "--since", "2025-12-01", "--ledger-db", str(ledger_p), "--cache-dir", str(cache_dir)]) == 0
    assert cli_main(["reconcile-staged", "--company", "aapl", "--ledger-db", str(ledger_p)]) == 0
    assert cli_main(["approve-observations", "--company", "aapl", "--approver", "ci", "--ledger-db", str(ledger_p)]) == 0
    assert cli_main(["promote-observations", "--company", "aapl", "--target-db", str(wh_p), "--ledger-db", str(ledger_p)]) == 0
    assert cli_main(["audit-licensing", "--format", "json"]) == 0
    assert cli_main(["ingestion-status", "--ledger-db", str(ledger_p)]) == 0


def test_hdfc_nse_xbrl_reconciles_against_verified_warehouse_and_blocks_public(tmp_path: Path) -> None:
    """Verify HDFC 2026-Q3 XBRL matches tracked baseline while blocked publicly (clean-checkout safe)."""
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "hdfc_ledger.db")
    cache = ProviderCache(tmp_path / "cache")
    nse = NseXbrlProvider(cache)

    catalog_path, xml, _ = _seed_hdfc_xbrl_catalog_and_xml(tmp_path / "nse_seed")
    cat = nse.discover(catalog_path, "hdfc")
    filing = next(r for r in cat.records if "standalone" in (r.get("scope") or ""))
    acq = nse.facts(filing, path=xml)
    assert acq.records == nse.facts(filing, path=xml, offline=True).records

    st = stage_provider_acquisition(
        ledger, acq, reg, company_identifier="hdfc", source_key="nse:hdfc:2026q3_standalone"
    )
    assert st.valid_count == 10

    # Compare read-only against verified Phase 9 rows from the tracked analytical export.
    baseline = tmp_path / "banking.duckdb"
    _init_banking_warehouse(baseline, load_hdfc_baseline=True)
    rec = reconcile_staged_observations(
        ledger,
        reg,
        company_id="hdfc",
        target_db_path=baseline,
        allow_restricted_internal=True,
    )
    assert rec.reconciled_matches == 10
    assert rec.quarantined_conflicts == 0

    # Public deployment gate must still refuse restricted NSE facts even after valid numerical match.
    pub_approve = approve_observations(ledger, company_id="hdfc", approver="pub")
    assert pub_approve.approved_count == 0

    # A prior approval from an older implementation cannot bypass the current gate.
    with ledger.connect() as conn:
        conn.execute("UPDATE staged_observations SET approval_status = 'approved' WHERE validation_status = 'valid'")
    public_target = tmp_path / "web" / "public" / "warehouse.duckdb"
    promotion = promote_observations(ledger, reg, target_db_path=public_target)
    assert promotion.inserted_count == 0
    assert not public_target.exists()


def test_incremental_delta_skips_unchanged_subfilings_and_reject_flow(tmp_path: Path) -> None:
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "delta_ledger.db")

    f1 = {
        "entity_id": "0000320193",
        "taxonomy": "us-gaap",
        "metric": "Assets",
        "value": 379297000000.0,
        "unit": "USD",
        "scope": "filing_entity",
        "period_end": "2025-12-27",
        "period_type": "instant",
        "accession": "0000320193-26-000006",
        "filed_at": "2026-01-30",
    }
    f2 = {
        "entity_id": "0000320193",
        "taxonomy": "us-gaap",
        "metric": "Assets",
        "value": 371082000000.0,
        "unit": "USD",
        "scope": "filing_entity",
        "period_end": "2026-03-28",
        "period_type": "instant",
        "accession": "0000320193-26-000013",
        "filed_at": "2026-05-01",
    }
    st1 = stage_provider_acquisition(
        ledger, _make_acq(provider="edgar", entity="aapl", sha="bundle_v1", records=[f1]), reg, source_key="edgar:aapl:delta"
    )
    assert st1.normalised_total == 1

    # Second bundle contains unchanged f1 + new f2 -> only f2 is processed.
    st2 = stage_provider_acquisition(
        ledger, _make_acq(provider="edgar", entity="aapl", sha="bundle_v2", records=[f1, f2]), reg, source_key="edgar:aapl:delta"
    )
    assert st2.unchanged_facts_skipped == 1
    assert st2.normalised_total == 1

    # Exercise CLI reject-observations workflow cleanly.
    reconcile_staged_observations(ledger, reg, company_id="aapl")
    assert cli_main([
        "reject-observations", "--company", "aapl", "--reviewer", "qa_lead", "--reason", "Holding batch", "--ledger-db", str(tmp_path / "delta_ledger.db")
    ]) == 0
    promo = promote_observations(ledger, reg, target_db_path=tmp_path / "delta.duckdb", company_id="aapl")
    assert promo.inserted_count == 0


def test_stage_refresh_and_widened_date_filter(tmp_path: Path, monkeypatch, capsys) -> None:
    payloads = iter([_apple_response(), _apple_response(include_older=True)])

    def get(_transport, url, *, user_agent):
        assert url.endswith("CIK0000320193.json")
        assert user_agent == "Quantour tests analyst@example.org"
        return next(payloads)

    monkeypatch.setenv("QUANTOUR_SEC_USER_AGENT", "Quantour tests analyst@example.org")
    monkeypatch.setattr(HttpTransport, "get", get)
    cli = ["stage-provider", "--provider", "edgar", "--company", "aapl", "--format", "json",
           "--cache-dir", str(tmp_path / "cache"), "--ledger-db", str(tmp_path / "ledger.db")]

    assert cli_main([*cli, "--since", "2025-12-01"]) == 0
    assert json.loads(capsys.readouterr().out)["valid_count"] == 1
    assert cli_main([*cli, "--refresh", "--since", "2025-12-01"]) == 0
    assert json.loads(capsys.readouterr().out)["unchanged_facts_skipped"] == 1
    assert cli_main([*cli, "--offline", "--since", "2025-01-01"]) == 0
    widened = json.loads(capsys.readouterr().out)
    assert widened["unchanged_facts_skipped"] == 1
    assert widened["valid_count"] == 1
    assert cli_main([*cli, "--offline", "--since", "2025-01-01"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped_unchanged"] is True


def test_reconciliation_blocks_wrong_taxonomy_currency_and_period_windows(tmp_path: Path) -> None:
    registry = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")
    base = {"taxonomy": "us-gaap", "scope": "filing_entity", "metric": "OperatingIncomeLoss",
            "currency": "USD", "unit": "USD", "value": 1_000_000_000, "period_type": "duration",
            "period_start": "2025-04-01", "period_end": "2025-06-30", "accession": "0000320193-25-000073"}
    facts = [base, {**base, "period_start": "2025-04-04", "period_end": "2025-06-28",
                    "accession": "0000320193-25-000074"},
             {**base, "taxonomy": "ifrs-full"}, {**base, "currency": "EUR"}]
    payload = _make_acq(provider="edgar", entity="aapl", records=facts, sha="dates-and-taxonomies")
    staged = stage_provider_acquisition(ledger, payload, registry)
    assert staged.valid_count == 2
    assert staged.blocked_count == 2

    result = reconcile_staged_observations(ledger, registry, company_id="aapl")
    assert result.duplicates_superseded == 0
    assert result.quarantined_conflicts == 2
    assert approve_observations(ledger, approver="test").approved_count == 0


def test_apple_promotion_preserves_shared_warehouse_definitions(tmp_path: Path) -> None:
    registry = load_ingestion_registry()
    cache = ProviderCache(tmp_path / "cache")
    _seed_apple_cache(cache)
    acq = EdgarProvider(cache).facts("320193", offline=True)
    ledger = IngestionLedger(tmp_path / "ledger.db")
    target = tmp_path / "existing.duckdb"
    _init_banking_warehouse(target)

    stage_provider_acquisition(ledger, acq, registry)
    reconcile_staged_observations(ledger, registry)
    assert approve_observations(ledger, approver="test").approved_count == 1

    # Dry-run leaves target warehouse byte-identical while proposing the clean insert.
    before = target.read_bytes()
    dry = promote_observations(ledger, registry, target_db_path=target, dry_run=True)
    assert dry.inserted_count == 1
    assert dry.blocked_overwrite_count == 0
    assert target.read_bytes() == before

    # Live promotion upgrades shared schema cleanly and inserts Apple without colliding with banking dimensions.
    live = promote_observations(ledger, registry, target_db_path=target, dry_run=False)
    assert live.inserted_count == 1
    assert live.blocked_overwrite_count == 0

    conn = duckdb.connect(str(target), read_only=True)
    try:
        met_rows = conn.execute(
            "SELECT industry_id, metric_id, canonical_unit FROM metrics WHERE metric_id = 'total_assets' ORDER BY industry_id"
        ).fetchall()
        assert met_rows == [
            ("banking", "total_assets", "INR_CRORE"),
            ("global_technology", "total_assets", "USD_MILLION"),
        ]
        shared_p = conn.execute(
            "SELECT fiscal_period_code, fiscal_year FROM reporting_periods WHERE period_id = '2025-Q4'"
        ).fetchone()
        assert shared_p == ("Q3_FY26", "FY2026")
        aapl_p = conn.execute(
            "SELECT fiscal_period_code, fiscal_year FROM entity_fiscal_periods WHERE company_id = 'aapl' AND period_id = '2025-Q4'"
        ).fetchone()
        assert aapl_p == ("Q1_FY26", "FY2026")
    finally:
        conn.close()


def test_nse_stage_cli_uses_local_catalog_selection(tmp_path: Path, capsys) -> None:
    catalog_path, _, _ = _seed_hdfc_xbrl_catalog_and_xml(tmp_path / "nse_cli_seed")
    args = [
        "stage-provider",
        "--provider",
        "nse",
        "--company",
        "hdfc",
        "--catalog",
        str(catalog_path),
        "--format",
        "json",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--ledger-db",
        str(tmp_path / "ledger.db"),
    ]
    assert cli_main(args) == 1
    error = capsys.readouterr().err
    assert "Select one" in error
    assert "Traceback" not in error
    assert cli_main([*args, "--offline", "--period-end", "2026-09-30", "--scope", "standalone"]) == 1
    assert "No cached nse snapshot" in capsys.readouterr().err
    assert cli_main([*args, "--period-end", "2026-09-30", "--scope", "standalone"]) == 0
    assert json.loads(capsys.readouterr().out)["valid_count"] == 10


def test_shared_warehouse_copy_promotion_preserves_telecom_and_banking_analytics(tmp_path: Path) -> None:
    from quantour.industries.banking.analytics import analyze_deposits_and_advances, analyze_nii_and_nim, summarize_banking_overview
    from quantour.industries.telecom.analytics import benchmark_arpu, compute_hhi_concentration

    shared_copy = tmp_path / "shared_quantour_copy.duckdb"
    _init_legacy_shared_warehouse(shared_copy)

    # Snapshot existing analytical outputs before promoting SEC EDGAR data into the shared copy.
    pre_hhi = [h.to_dict() for h in compute_hhi_concentration(period_id="2026-Q3", db_path=shared_copy)]
    pre_arpu = benchmark_arpu(period_id="2026-Q3", db_path=shared_copy)
    pre_bank_ov = summarize_banking_overview(period_id="2026-Q3", db_path=shared_copy)
    pre_bank_nii = analyze_nii_and_nim(period_id="2026-Q3", db_path=shared_copy)
    pre_bank_dep = analyze_deposits_and_advances(period_id="2026-Q3", db_path=shared_copy)

    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "shared_ledger.db")
    edgar_sample = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha="sha_shared_demo",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            },
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "RevenueFromContractWithCustomerExcludingAssessedTax",
                "value": 109417000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_start": "2026-03-29",
                "period_end": "2026-06-27",
                "period_type": "duration",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            },
        ],
    )
    st = stage_provider_acquisition(ledger, edgar_sample, reg)
    assert st.valid_count == 2
    reconcile_staged_observations(ledger, reg, company_id="aapl", target_db_path=shared_copy)
    assert approve_observations(ledger, company_id="aapl", approver="hardening_qa").approved_count == 2

    promo = promote_observations(ledger, reg, target_db_path=shared_copy, company_id="aapl")
    assert promo.inserted_count == 2
    assert promo.blocked_overwrite_count == 0

    # Verify Telecom & Banking analytical results remain identical after Apple promotion.
    assert [h.to_dict() for h in compute_hhi_concentration(period_id="2026-Q3", db_path=shared_copy)] == pre_hhi
    assert benchmark_arpu(period_id="2026-Q3", db_path=shared_copy) == pre_arpu
    assert summarize_banking_overview(period_id="2026-Q3", db_path=shared_copy) == pre_bank_ov
    assert analyze_nii_and_nim(period_id="2026-Q3", db_path=shared_copy) == pre_bank_nii
    assert analyze_deposits_and_advances(period_id="2026-Q3", db_path=shared_copy) == pre_bank_dep

    # Verify Apple rows carry accurate provenance (NULL page_number & confidence_score, real context/checksum)
    # and entity-specific Q3_FY26 fiscal code while reporting_periods keeps India Q1_FY27!
    conn = duckdb.connect(str(shared_copy), read_only=True)
    try:
        india_p = conn.execute(
            "SELECT fiscal_period_code, fiscal_year FROM reporting_periods WHERE period_id = '2026-Q2'"
        ).fetchone()
        assert india_p == ("Q1_FY27", "FY2027")
        audit_rows = conn.execute(
            """
            SELECT o.metric_id, o.canonical_unit, o.fiscal_period_code, o.source_page_number, o.confidence_score,
                   s.page_count, s.sha256_checksum, s.document_url,
                   c.accession, c.taxonomy, c.concept, CAST(c.source_period_start AS VARCHAR), CAST(c.source_period_end AS VARCHAR), c.source_currency
            FROM v_observation_audit o
            JOIN sources s ON o.source_id = s.source_id
            JOIN ingestion_observation_context c ON o.observation_id = c.observation_id
            WHERE o.company_id = 'aapl'
            ORDER BY o.metric_id
            """
        ).fetchall()
        assert len(audit_rows) == 2
        assert audit_rows[0][:6] == ("revenue", "USD_MILLION", "Q3_FY26", None, None, None)
        assert audit_rows[0][8:] == ("0000320193-26-000020", "us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "2026-03-29", "2026-06-27", "USD")
        assert audit_rows[1][:6] == ("total_assets", "USD_MILLION", "Q3_FY26", None, None, None)
        assert audit_rows[1][8:] == ("0000320193-26-000020", "us-gaap", "Assets", None, "2026-06-27", "USD")
    finally:
        conn.close()


def test_public_snapshot_fail_closed_and_row_level_filtering(tmp_path: Path) -> None:
    from quantour.ingestion.licensing import build_public_snapshot

    shared_copy = tmp_path / "shared.duckdb"
    baseline_rows = _init_legacy_shared_warehouse(shared_copy)

    # Strict licensing mode: pure banking/telecom copy has zero verified EDGAR sources -> fail_if_empty aborts cleanly.
    blocked_out = tmp_path / "blocked_public.duckdb"
    with pytest.raises(PermissionError, match="Fail-closed public snapshot aborted"):
        build_public_snapshot(
            shared_copy,
            blocked_out,
            fail_if_empty=True,
            deployment_policy="strict_licensing",
        )
    assert not blocked_out.exists()

    # Owner mode keeps the legacy research observations and records their strict-policy eligibility.
    owner_out = tmp_path / "owner_full_snapshot.duckdb"
    owner_res = build_public_snapshot(shared_copy, owner_out, fail_if_empty=True)
    assert owner_res.deployment_policy == "owner_full_data"
    assert owner_res.policy_selected_by == "project_owner"
    assert owner_res.included_rows == baseline_rows
    assert owner_res.strict_eligible_rows == 0
    assert owner_res.unresolved_licensing_rows_included == baseline_rows

    # Add AAPL SEC EDGAR observations (sec.gov public domain, real 64-char SHA-256) into the mixed shared warehouse copy.
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")
    edgar_acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha=hashlib.sha256(b"aapl-edgar-pub").hexdigest(),
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            }
        ],
    )
    stage_provider_acquisition(ledger, edgar_acq, reg)
    reconcile_staged_observations(ledger, reg, company_id="aapl", target_db_path=shared_copy)
    approve_observations(ledger, company_id="aapl", approver="pub_gate")
    promote_observations(ledger, reg, target_db_path=shared_copy, company_id="aapl")

    public_out = tmp_path / "public_snapshot.duckdb"
    assert cli_main([
        "build-public-snapshot",
        "--source-db", str(shared_copy),
        "--output-db", str(public_out),
        "--policy", "strict_licensing",
        "--fail-if-empty",
        "--format", "json",
    ]) == 0

    conn = duckdb.connect(str(public_out), read_only=True)
    try:
        rows = conn.execute("SELECT company_id, industry_id, source_id FROM observations").fetchall()
        assert rows == [("aapl", "global_technology", "aapl_edgar_0000320193_26_000020")]
        src_types = conn.execute("SELECT DISTINCT source_type FROM sources").fetchall()
        assert src_types == [("edgar_filing",)]
    finally:
        conn.close()
    manifest = json.loads((tmp_path / "public_snapshot_manifest.json").read_text(encoding="utf-8"))
    assert manifest["included_rows"] == 1
    assert manifest["excluded_rows"] == baseline_rows
    assert manifest["excluded_rows"] >= 750
    assert any(k.startswith("excluded_nse_exchange_restricted") for k in manifest["exclusion_reasons"])
    assert any(k.startswith("excluded_unresolved_derived_rights") for k in manifest["exclusion_reasons"])


@pytest.mark.parametrize("legacy_rollback", [False, True])
def test_promotion_recovery_after_commit_interruption_is_idempotent(tmp_path: Path, legacy_rollback: bool) -> None:
    from quantour.ingestion.promotion import recover_pending_promotions

    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "rec_ledger.db")
    wh_db = tmp_path / "rec_warehouse.duckdb"

    acq1 = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha="sha_rec_1",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
            }
        ],
    )
    stage_provider_acquisition(ledger, acq1, reg, source_key="edgar:aapl:rec")
    reconcile_staged_observations(ledger, reg, company_id="aapl")
    approve_observations(ledger, company_id="aapl", approver="qa")

    # Simulate crash strictly AFTER DuckDB COMMIT and BEFORE SQLite ledger finalize!
    with pytest.raises(RuntimeError, match="Simulated failure after DuckDB COMMIT"):
        promote_observations(
            ledger, reg, target_db_path=wh_db, company_id="aapl", simulate_failure_after_commit=True
        )

    # Confirm DuckDB committed the row while SQLite intent is still 'pending_commit' and staged row 'unpromoted'.
    con = duckdb.connect(str(wh_db), read_only=True)
    assert con.execute("SELECT canonical_value FROM observations").fetchall() == [(383266.0,)]
    con.close()
    assert ledger.fetch_observations(company_id="aapl")[0]["promotion_status"] == "unpromoted"

    if legacy_rollback:
        # An older process could mark the intent rolled back just before DuckDB committed.
        with ledger.connect() as conn:
            conn.execute("UPDATE promotion_intents SET status = 'rolled_back'")

    # Retrying promote cleanly recovers the committed intent, finalizes SQLite, and inserts 0 duplicates.
    retry = promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl")
    assert len(retry.recovered_promotions) == 1
    assert retry.recovered_promotions[0]["recovery_status"] == "recovered"
    assert retry.inserted_count == 0
    assert ledger.fetch_observations(company_id="aapl")[0]["promotion_status"] == "promoted"

    # Second recovery invocation / promote retry must remain completely idempotent.
    assert recover_pending_promotions(ledger, target_db_path=wh_db) == []
    with ledger.connect() as conn:
        intents = conn.execute("SELECT status FROM promotion_intents").fetchall()
    assert [r[0] for r in intents] == ["recovered"]


def test_migration_failure_after_drop_rolls_back_atomically(tmp_path: Path) -> None:
    """Blocker 1: Mid-migration crash after dropping legacy tables rolls back with 0 rows lost."""
    shared_copy = tmp_path / "legacy_shared.duckdb"
    baseline_count = _init_legacy_shared_warehouse(shared_copy)

    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "mig_ledger.db")
    acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha=hashlib.sha256(b"mig-rollback").hexdigest(),
        url="https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            }
        ],
    )
    stage_provider_acquisition(ledger, acq, reg, source_key="edgar:aapl:mig")
    reconcile_staged_observations(ledger, reg, company_id="aapl", target_db_path=shared_copy)
    approve_observations(ledger, company_id="aapl", approver="qa")

    with pytest.raises(RuntimeError, match="Simulated interruption after dropping legacy tables during migration"):
        promote_observations(
            ledger, reg, target_db_path=shared_copy, company_id="aapl", simulate_failure_after_drop=True
        )

    conn = duckdb.connect(str(shared_copy), read_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == baseline_count
        pks = conn.execute(
            "SELECT constraint_column_names FROM duckdb_constraints() "
            "WHERE table_name = 'metrics' AND constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        assert pks == [(["metric_id"],)]
        ctx_tables = conn.execute(
            "SELECT table_name FROM duckdb_tables() WHERE table_name = 'ingestion_observation_context'"
        ).fetchall()
        assert ctx_tables == []
    finally:
        conn.close()

    with ledger.connect() as lconn:
        assert [r[0] for r in lconn.execute("SELECT status FROM promotion_intents").fetchall()] == ["pending_commit"]
    assert ledger.fetch_observations(company_id="aapl")[0]["promotion_status"] == "unpromoted"

    retry = promote_observations(ledger, reg, target_db_path=shared_copy, company_id="aapl")
    assert len(retry.recovered_promotions) == 1
    assert retry.recovered_promotions[0]["recovery_status"] == "rolled_back"
    assert retry.inserted_count == 1
    with ledger.connect() as lconn:
        statuses = [r[0] for r in lconn.execute("SELECT status FROM promotion_intents ORDER BY created_at ASC").fetchall()]
        assert statuses == ["rolled_back", "completed"]
    conn = duckdb.connect(str(shared_copy), read_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == baseline_count + 1
        pks = conn.execute(
            "SELECT constraint_column_names FROM duckdb_constraints() "
            "WHERE table_name = 'metrics' AND constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        assert pks == [(["industry_id", "metric_id"],)]
    finally:
        conn.close()


def test_public_snapshot_blocks_self_overwrite_non_filing_url_and_bad_checksum(tmp_path: Path, monkeypatch) -> None:
    """Blocker 2: Reject source==output paths, non-filing SEC URLs, and malformed SHA-256 checksums."""
    from quantour.ingestion.licensing import build_public_snapshot, evaluate_row_redistribution_eligibility

    # Unit checks for strict URL and checksum verification
    ok_row = {
        "source_id": "s1",
        "source_type": "edgar_filing",
        "extraction_method": "automated_edgar",
        "validation_status": "valid",
        "canonical_value": 383266.0,
        "review_status": "verified",
        "document_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl.htm",
        "sha256_checksum": hashlib.sha256(b"valid").hexdigest(),
    }
    assert evaluate_row_redistribution_eligibility(ok_row, deployment_policy="strict_licensing")[0] is True

    bad_url = dict(ok_row, document_url="https://www.sec.gov/robots.txt")
    assert evaluate_row_redistribution_eligibility(bad_url, deployment_policy="strict_licensing") == (
        False,
        "excluded_non_filing_sec_url",
    )

    bad_hex = dict(ok_row, sha256_checksum="z" * 64)
    assert evaluate_row_redistribution_eligibility(bad_hex, deployment_policy="strict_licensing") == (
        False,
        "excluded_malformed_checksum",
    )

    bad_len = dict(ok_row, sha256_checksum="deadbeef")
    assert evaluate_row_redistribution_eligibility(bad_len, deployment_policy="strict_licensing") == (
        False,
        "excluded_malformed_checksum",
    )

    # Populate warehouse with 1 valid SEC observation, then attempt self-overwrite via exact and alias paths.
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "snap_ledger.db")
    wh_db = tmp_path / "snap_wh.duckdb"
    valid_acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha=hashlib.sha256(b"valid-sec").hexdigest(),
        url="https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            }
        ],
    )
    stage_provider_acquisition(ledger, valid_acq, reg, source_key="edgar:aapl:snap")
    reconcile_staged_observations(ledger, reg, company_id="aapl")
    approve_observations(ledger, company_id="aapl", approver="qa")
    promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl")

    before_sha = hashlib.sha256(wh_db.read_bytes()).hexdigest()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="Refusing in-place public snapshot"):
        build_public_snapshot(wh_db, Path("snap_wh.duckdb"), fail_if_empty=True)
    assert cli_main([
        "build-public-snapshot", "--source-db", str(wh_db), "--output-db", "./snap_wh.duckdb", "--policy", "strict_licensing", "--fail-if-empty"
    ]) == 1
    assert hashlib.sha256(wh_db.read_bytes()).hexdigest() == before_sha

    # Also verify non-filing SEC URL / bad checksum rows promoted into DB never pass strict public snapshot gate.
    for suffix, url, sha in (
        ("robots", "https://www.sec.gov/robots.txt", hashlib.sha256(b"r").hexdigest()),
        ("badsha", "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm", "not-a-sha256-hex"),
    ):
        l2 = IngestionLedger(tmp_path / f"l_{suffix}.db")
        w2 = tmp_path / f"w_{suffix}.duckdb"
        acq2 = _make_acq(
            provider="edgar",
            entity="0000320193",
            sha=sha,
            url=url,
            records=[
                {
                    "entity_id": "0000320193",
                    "taxonomy": "us-gaap",
                    "metric": "Assets",
                    "value": 383266000000.0,
                    "unit": "USD",
                    "currency": "USD",
                    "scope": "filing_entity",
                    "period_end": "2026-06-27",
                    "period_type": "instant",
                    "accession": "0000320193-26-000020",
                    "filed_at": "2026-07-31",
                    "filing_url": url,
                }
            ],
        )
        stage_provider_acquisition(l2, acq2, reg, source_key=f"edgar:aapl:{suffix}")
        reconcile_staged_observations(l2, reg, company_id="aapl")
        approve_observations(l2, company_id="aapl", approver="qa")
        promote_observations(l2, reg, target_db_path=w2, company_id="aapl")
        out2 = tmp_path / f"pub_{suffix}.duckdb"
        with pytest.raises(PermissionError, match="Fail-closed public snapshot aborted"):
            build_public_snapshot(w2, out2, fail_if_empty=True, deployment_policy="strict_licensing")
        assert not out2.exists()


def test_promotion_recovery_matches_relative_and_absolute_paths(tmp_path: Path, monkeypatch) -> None:
    """Blocker 3: Interruption logged with relative path recovers cleanly when called with absolute path."""
    monkeypatch.chdir(tmp_path)
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "rel_rec_ledger.db")
    rel_wh = Path("rel_rec_wh.duckdb")

    acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha=hashlib.sha256(b"rel-abs-rec").hexdigest(),
        url="https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "Assets",
                "value": 383266000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_end": "2026-06-27",
                "period_type": "instant",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            }
        ],
    )
    stage_provider_acquisition(ledger, acq, reg, source_key="edgar:aapl:rel")
    reconcile_staged_observations(ledger, reg, company_id="aapl")
    approve_observations(ledger, company_id="aapl", approver="qa")

    with pytest.raises(RuntimeError, match="Simulated failure after DuckDB COMMIT"):
        promote_observations(
            ledger, reg, target_db_path=rel_wh, company_id="aapl", simulate_failure_after_commit=True
        )

    # Recover using the resolved absolute equivalent path
    abs_recovered = recover_pending_promotions(ledger, target_db_path=tmp_path / "rel_rec_wh.duckdb")
    assert len(abs_recovered) == 1
    assert abs_recovered[0]["recovery_status"] == "recovered"
    assert ledger.fetch_observations(company_id="aapl")[0]["promotion_status"] == "promoted"

    retry = promote_observations(ledger, reg, target_db_path=rel_wh, company_id="aapl")
    assert retry.recovered_promotions == ()
    assert retry.inserted_count == 0


def test_evidence_api_and_fiscal_end_provenance_accuracy(tmp_path: Path) -> None:
    """Blocker 4: Evidence API preserves NULL confidence_score and views reflect filing period_end_date."""
    from fastapi.testclient import TestClient
    from quantour.api.dependencies import get_ro_db
    from quantour.api.main import create_app

    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ev_ledger.db")
    wh_db = tmp_path / "ev_wh.duckdb"
    acq = _make_acq(
        provider="edgar",
        entity="0000320193",
        sha=hashlib.sha256(b"ev-accuracy").hexdigest(),
        url="https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
        records=[
            {
                "entity_id": "0000320193",
                "taxonomy": "us-gaap",
                "metric": "RevenueFromContractWithCustomerExcludingAssessedTax",
                "value": 109417000000.0,
                "unit": "USD",
                "currency": "USD",
                "scope": "filing_entity",
                "period_start": "2026-03-29",
                "period_end": "2026-06-27",
                "period_type": "duration",
                "accession": "0000320193-26-000020",
                "filed_at": "2026-07-31",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/q3_26.htm",
            }
        ],
    )
    stage_provider_acquisition(ledger, acq, reg, source_key="edgar:aapl:ev")
    reconcile_staged_observations(ledger, reg, company_id="aapl")
    approve_observations(ledger, company_id="aapl", approver="qa")
    promote_observations(ledger, reg, target_db_path=wh_db, company_id="aapl")

    conn = duckdb.connect(str(wh_db), read_only=True)
    try:
        row = conn.execute(
            "SELECT observation_id, CAST(period_end_date AS VARCHAR), fiscal_period_code, confidence_score, source_page_number "
            "FROM v_observation_audit WHERE company_id = 'aapl'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    obs_id, period_end, fiscal_code, conf, page_no = row
    assert period_end == "2026-06-27"
    assert fiscal_code == "Q3_FY26"
    assert conf is None
    assert page_no is None

    def _override_db():
        with QuantourDatabase(wh_db, read_only=True) as db:
            yield db

    test_app = create_app()
    test_app.dependency_overrides[get_ro_db] = _override_db
    try:
        with TestClient(test_app) as client:
            resp = client.get(f"/api/v1/evidence/observations/{obs_id}")
        assert resp.status_code == 200
        payload = resp.json()
        assert "confidence_score" in payload
        assert payload["confidence_score"] is None
        assert payload["source_page_number"] is None
        assert payload["period_end_date"] == "2026-06-27"
        assert payload["fiscal_period_code"] == "Q3_FY26"
    finally:
        test_app.dependency_overrides.clear()


@pytest.mark.parametrize("alias", ["same-output", "source-hard-link", "output-hard-link", "output-symlink"])
def test_public_snapshot_manifest_cannot_alias_either_database(tmp_path: Path, alias: str) -> None:
    from quantour.ingestion.licensing import build_public_snapshot

    source = tmp_path / "research.duckdb"
    output = tmp_path / "public.duckdb"
    manifest = tmp_path / "manifest.json"
    source.write_bytes(b"original source")
    if alias == "same-output":
        manifest = output
    elif alias == "source-hard-link":
        manifest.hardlink_to(source)
    elif alias == "output-hard-link":
        output.write_bytes(b"original output")
        manifest.hardlink_to(output)
    elif alias == "output-symlink":
        manifest.symlink_to(output)

    expected = "source_db_path" if alias == "source-hard-link" else "output_db_path"
    with pytest.raises(ValueError, match=f"manifest_path cannot overwrite {expected}"):
        build_public_snapshot(source, output, manifest_path=manifest)
    assert source.read_bytes() == b"original source"
    if alias == "output-hard-link":
        assert output.read_bytes() == b"original output"
    else:
        assert not output.exists()


@pytest.fixture
def pending_apple_promotion(tmp_path: Path):
    registry = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "ledger.db")
    cache = ProviderCache(tmp_path / "cache")
    _seed_apple_cache(cache)
    facts = EdgarProvider(cache).facts("320193", offline=True)
    stage_provider_acquisition(ledger, facts, registry)
    reconcile_staged_observations(ledger, registry)
    assert approve_observations(ledger, approver="reviewer").approved_count == 1
    return ledger, registry


def test_recovery_in_gap_before_promotion_claim_prevents_warehouse_write(
    tmp_path: Path, monkeypatch, pending_apple_promotion
) -> None:
    from quantour.ingestion import promotion

    ledger, registry = pending_apple_promotion
    target = tmp_path / "warehouse.duckdb"
    claim = promotion._claim_pending_intent

    def recover_then_claim(conn, audit_id):
        recovered = recover_pending_promotions(ledger, target_db_path=target)
        assert [item["recovery_status"] for item in recovered] == ["rolled_back"]
        claim(conn, audit_id)

    with monkeypatch.context() as patch:
        patch.setattr(promotion, "_claim_pending_intent", recover_then_claim)
        with pytest.raises(ValueError, match="Another recovery closed this promotion"):
            promote_observations(ledger, registry, target_db_path=target)

    assert not target.exists()
    assert ledger.fetch_observations()[0]["promotion_status"] == "unpromoted"
    assert promote_observations(ledger, registry, target_db_path=target).inserted_count == 1


def test_recovery_waits_for_active_promotion_then_finishes_committed_intent(
    tmp_path: Path, monkeypatch, pending_apple_promotion
) -> None:
    from quantour.ingestion import promotion

    ledger, registry = pending_apple_promotion
    target = tmp_path / "warehouse.duckdb"
    writer_claimed = Event()
    reader_started = Event()
    allow_commit = Event()

    def pause_before_opening_warehouse(*args, **kwargs):
        writer_claimed.set()
        assert allow_commit.wait(timeout=8)
        return QuantourDatabase(*args, **kwargs)

    def recover():
        reader_started.set()
        return recover_pending_promotions(ledger, target_db_path=target)

    monkeypatch.setattr(promotion, "QuantourDatabase", pause_before_opening_warehouse)
    with ThreadPoolExecutor(max_workers=2) as executor:
        writer = executor.submit(
            promote_observations, ledger, registry, target_db_path=target, simulate_failure_after_commit=True
        )
        try:
            assert writer_claimed.wait(timeout=8)
            with ledger.connect() as probe:
                probe.execute("PRAGMA busy_timeout = 0")
                with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                    probe.execute("BEGIN IMMEDIATE")
            reader = executor.submit(recover)
            assert reader_started.wait(timeout=8)
        finally:
            allow_commit.set()
        with pytest.raises(RuntimeError, match="Simulated failure after DuckDB COMMIT"):
            writer.result(timeout=8)
        recovered = reader.result(timeout=8)

    assert [item["recovery_status"] for item in recovered] == ["recovered"]
    assert ledger.fetch_observations()[0]["promotion_status"] == "promoted"
    assert recover_pending_promotions(ledger, target_db_path=target) == []
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone() == (1,)
