"""Focused tests for Phase 9.6 universal ingestion, reconciliation, licensing, and promotion."""

from __future__ import annotations

import json
import csv
from dataclasses import fields
from datetime import datetime
from pathlib import Path

import duckdb
import pytest
import yaml

from quantour.cli import main as cli_main
from quantour.core.database import QuantourDatabase
from quantour.core.models import ObservationRecord
from quantour.industries.banking import BankingAdapter
from quantour.ingestion.licensing import audit_repository_licensing, check_deployment_eligibility
from quantour.ingestion.promotion import approve_observations, promote_observations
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
            with Path("data/processed/banking_cleaned_observations.csv").open() as file:
                rows = [row for row in csv.DictReader(file) if row["company_id"] == "hdfc"
                        and row["period_id"] == "2026-Q3" and row["reporting_scope"] == "hdfc_standalone"]
            observations = []
            for row in rows:
                data = {field.name: row[field.name] or None for field in fields(ObservationRecord)}
                for name in ("canonical_value", "confidence_score", "transformation_factor"):
                    data[name] = float(data[name]) if data[name] is not None else None
                data["source_page_number"] = int(data["source_page_number"]) if data["source_page_number"] else None
                data["ingested_at"] = datetime.fromisoformat(data["ingested_at"])
                observations.append(ObservationRecord(**data))
            db.upsert_observations(observations)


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
    ok_nse_pub, _ = check_deployment_eligibility(
        provider="nse", restricted=True, review_status="verified", validation_status="valid"
    )
    assert ok_pub is True
    assert ok_yahoo is False and "yfinance" in msg_y
    assert ok_nse_pub is False

    audit = audit_repository_licensing(Path("."))
    assert audit.yahoo_tracked_count == 0
    assert audit.cache_ignored_in_git is True
    assert audit.nse_tracked_xbrl_count == 36
    assert audit.unresolved_rights_count >= 1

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
    """Verify real HDFC 2026-Q3 XBRL matches production DuckDB read-only baseline while blocked publicly."""
    reg = load_ingestion_registry()
    ledger = IngestionLedger(tmp_path / "hdfc_ledger.db")
    cache = ProviderCache(tmp_path / "cache")
    nse = NseXbrlProvider(cache)

    cat = nse.discover(Path("data/raw/source_manifest.csv"), "hdfc")
    filing = next(r for r in cat.records if "2026-Q3_standalone" in (r.get("local_path") or ""))
    xml = Path("data/raw/banking/xbrl/hdfc_2026-Q3_standalone.xml")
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
    before = target.read_bytes()

    for dry_run in (True, False):
        result = promote_observations(ledger, registry, target_db_path=target, dry_run=dry_run)
        assert result.blocked_overwrite_count == 1
        assert result.inserted_count == 0
        assert target.read_bytes() == before


def test_nse_stage_cli_uses_local_catalog_selection(tmp_path: Path, capsys) -> None:
    args = ["stage-provider", "--provider", "nse", "--company", "hdfc", "--format", "json",
            "--cache-dir", str(tmp_path / "cache"), "--ledger-db", str(tmp_path / "ledger.db")]
    assert cli_main(args) == 1
    error = capsys.readouterr().err
    assert "Select one" in error
    assert "Traceback" not in error
    assert cli_main([*args, "--offline", "--period-end", "2026-09-30", "--scope", "standalone"]) == 1
    assert "No cached nse snapshot" in capsys.readouterr().err
    assert cli_main([*args, "--period-end", "2026-09-30", "--scope", "standalone"]) == 0
    assert json.loads(capsys.readouterr().out)["valid_count"] == 10

