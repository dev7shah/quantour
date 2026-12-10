"""Comprehensive automated tests for Quantour Part 2: Corporate Intelligence Engine."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import pandas as pd
import pytest

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.api.public_bundle import require_public_bundle
from quantour.cli import main as cli_main
from quantour.corporate.actions import compute_corporate_action_analytics, reconcile_corporate_actions, validate_corporate_action
from quantour.corporate.classifier import (
    DeterministicAnnouncementClassifier,
    date_to_indian_period,
    indian_fy_to_calendar_period,
)
from quantour.corporate.dedup import reconcile_announcements_to_events
from quantour.corporate.documents import CorporateDocumentProcessor, extract_non_pdf_text, search_corporate_and_base_rag
from quantour.corporate.earnings import (
    build_earnings_calendar,
    build_earnings_digest,
    extract_and_stage_nse_xbrl,
    parse_indian_xbrl_facts,
    process_earnings_releases,
)
from quantour.corporate.event_market import (
    analyze_entity_event_reactions,
    assign_effective_trading_session,
    compute_event_window_from_series,
)
from quantour.corporate.models import (
    AttachmentRef,
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    CorporateDocumentRecord,
    EarningsCalendarEventRecord,
    EarningsReleaseRecord,
)
from quantour.corporate.providers.base import CorporateProviderError, assert_allowed_url, validate_xml_no_dtd
from quantour.corporate.providers.ir import OfficialIrProvider, extract_disclosure_links_from_html
from quantour.corporate.registry import get_corporate_registry
from quantour.corporate.reports import generate_corporate_report, list_corporate_report_templates
from quantour.corporate.service import CorporateService
from quantour.corporate.storage import CorporateStore
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.market.models import MarketCandleRecord
from quantour.market.registry import get_instrument_registry
from quantour.market.service import MarketService
from quantour.mcp.server import create_mcp_server


def _ann(
    *,
    aid: str,
    entity_id: str = "hdfc",
    provider: str = "nse_corporate",
    exchange: str = "NSE",
    title: str = "Outcome of Board Meeting - Financial Results Q3 FY26",
    category: str = "financial_results",
    pub_utc: datetime | None = None,
    doc_hash: str | None = None,
    source_url: str | None = None,
) -> CorporateAnnouncementRecord:
    ts = pub_utc or datetime(2026, 1, 17, 10, 30, tzinfo=UTC)
    url = source_url or f"https://nsearchives.nseindia.com/corporate/{aid}.pdf"
    return CorporateAnnouncementRecord(
        announcement_id=aid,
        entity_id=entity_id,
        company_id=entity_id,
        instrument_id="hdfc_bank_nse",
        provider=provider,
        exchange=exchange,
        original_source_id=f"src_{aid}",
        original_title=title,
        normalized_title=title.lower(),
        original_category="Financial Results",
        normalized_category=category,  # type: ignore[arg-type]
        multi_label_categories=[category],  # type: ignore[list-item]
        classification_status="classified",
        publication_timestamp_utc=ts,
        publication_timestamp_exchange=ts.isoformat(),
        event_date=ts.date(),
        first_discovered_at_utc=ts,
        acquired_at_utc=ts,
        last_updated_at_utc=ts,
        source_url=url,
        attachment_count=1,
        attachments=[AttachmentRef(url=url, sha256=doc_hash)],
        document_hashes=[doc_hash] if doc_hash else [],
        reporting_period="2025-Q4",
        materiality="financial_results",
    )


def test_corporate_registry_entities_aliases_and_relationships() -> None:
    reg = get_corporate_registry()
    assert len(reg.entities()) == 8
    assert reg.require("JPL").entity_id == "jio"
    assert reg.require("545004").entity_id == "jio"
    assert reg.require("INE0BJO01010").entity_id == "jio"
    # Historical pre-split HDFC ISIN still resolves to hdfc
    assert reg.require("INE040A01018").entity_id == "hdfc"
    assert reg.require("0001103838").entity_id == "icici"
    assert reg.require("airtel").cin is None  # missing CIN explicitly null
    assert reg.require("jio").cin is None

    rels = reg.relationships_for("jio")
    assert any(r.source_entity_id == "reliance" and r.target_entity_id == "jio" for r in rels)
    assert any(r.source_entity_id == "rjil" and r.target_entity_id == "jio" for r in rels)

    resolved = [e.entity_id for e in reg.resolve_entities_in_text("Compare HDFC Bank, Jio Platforms, and Airtel")]
    assert resolved == ["hdfc", "jio", "airtel"]


def test_classifier_multilabel_indian_fy_and_unresolved() -> None:
    clf = DeterministicAnnouncementClassifier()
    dec = clf.classify(
        title="Outcome of Board Meeting approving Q3 FY26 Unaudited Consolidated Financial Results and Interim Dividend",
        original_category="Outcome of Board Meeting",
    )
    assert dec.primary_category == "financial_results"
    assert "dividend" in dec.multi_label_categories
    assert dec.classification_status == "multi_label"
    assert dec.reporting_period == "2025-Q4"
    assert dec.reporting_scope == "consolidated"

    assert indian_fy_to_calendar_period(3, 2026) == ("2025-Q4", "Q3 FY26", "FY2025-26")
    assert date_to_indian_period(date(2026, 9, 30)) == ("2026-Q3", "Q2 FY27", "FY2026-27")

    unk = clf.classify(title="Completely ambiguous internal memo xyz123", original_category="MiscMemo")
    assert unk.classification_status == "unresolved"
    assert unk.materiality == "unresolved"


def test_dedup_reconciliation_hash_cross_exchange_and_revision() -> None:
    a_nse = _ann(
        aid="a1",
        provider="nse_corporate",
        exchange="NSE",
        title="HDFC Bank Q3 FY26 Unaudited Financial Results",
        doc_hash="sha_same_doc",
    )
    a_bse = _ann(
        aid="a2",
        provider="bse_corporate",
        exchange="BSE",
        title="HDFC Bank Limited - Q3 FY26 Unaudited Financial Results",
        pub_utc=datetime(2026, 1, 17, 10, 40, tzinfo=UTC),
        doc_hash="sha_same_doc",
    )
    a_cross = _ann(
        aid="a3",
        provider="official_ir",
        exchange="IR",
        title="HDFC Bank Q3 FY26 Unaudited Financial Results Release",
        pub_utc=datetime(2026, 1, 17, 11, 0, tzinfo=UTC),
    )
    a_rev = _ann(
        aid="a4",
        provider="nse_corporate",
        exchange="NSE",
        title="Corrigendum to HDFC Bank Q3 FY26 Unaudited Financial Results",
        pub_utc=datetime(2026, 1, 19, 9, 0, tzinfo=UTC),
    )

    updated, events, links = reconcile_announcements_to_events([a_nse, a_bse, a_cross, a_rev])
    assert len(updated) == 4
    assert len(events) == 2  # a1+a2+a3 collapse into one canonical event; a4 revision shares event_group_id
    main_ev = next(e for e in events if e.source_count == 3)
    assert set(main_ev.providers) == {"bse_corporate", "nse_corporate", "official_ir"}
    rev_ev = next(e for e in events if e.source_count == 1)
    assert rev_ev.event_group_id == main_ev.event_group_id == "grp_hdfc_2025-Q4"
    assert any(l.match_kind == "duplicate_document" for l in links)


def test_corporate_action_validation_reconciliation_and_yield(tmp_path: Path) -> None:
    bad_div = CorporateActionRecord(
        action_id="bad_div",
        entity_id="hdfc",
        company_id="hdfc",
        action_type="dividend",
        original_description="Negative dividend test",
        ex_date=date(2026, 6, 20),
        record_date=date(2026, 6, 15),  # before ex-date
        dividend_amount=-5.0,
        dividend_currency="INR",
        primary_provider="nse_corporate",
    )
    val_bad = validate_corporate_action(bad_div)
    assert val_bad.validation_status == "quarantined"
    assert any("Non-positive dividend" in n for n in val_bad.validation_notes)

    nse_div = CorporateActionRecord(
        action_id="act_nse",
        entity_id="hdfc",
        company_id="hdfc",
        instrument_id="hdfc_bank_nse",
        action_type="dividend",
        original_description="Dividend - Rs 13 Per Share",
        ex_date=date(2026, 6, 19),
        record_date=date(2026, 6, 19),
        dividend_amount=13.0,
        dividend_currency="INR",
        primary_provider="nse_corporate",
    )
    yahoo_div = CorporateActionRecord(
        action_id="act_yf",
        entity_id="hdfc",
        company_id="hdfc",
        instrument_id="hdfc_bank_nse",
        action_type="dividend",
        original_description="Yahoo dividend cross-check",
        ex_date=date(2026, 6, 19),
        dividend_amount=13.0,
        dividend_currency="INR",
        primary_provider="yahoo_actions",
    )
    reconciled = reconcile_corporate_actions([nse_div, yahoo_div, val_bad])
    assert len(reconciled) == 2
    good = next(a for a in reconciled if a.validation_status == "valid")
    assert good.primary_provider == "nse_corporate"
    assert {r["provider"] for r in good.source_references} == {"nse_corporate", "yahoo_actions"}

    analytics = compute_corporate_action_analytics(
        "hdfc",
        reconciled,
        latest_price=1000.0,
        price_as_of="2026-12-08",
        as_of_date=date(2026, 12, 8),
    )
    assert analytics["trailing_12m_dps"] == 13.0
    assert analytics["trailing_dividend_yield_pct"] == pytest.approx(1.3, rel=1e-3)
    assert "no double-adjustment applied" in analytics["yield_note"].lower()

    empty_analytics = compute_corporate_action_analytics("jio", [])
    assert empty_analytics["dividend_count"] == 0
    assert empty_analytics["trailing_dividend_yield_pct"] is None


def test_provider_security_bse_403_manual_import_ir_and_edgar(tmp_path: Path) -> None:
    reg = get_corporate_registry()
    with pytest.raises(CorporateProviderError, match="non-allowlisted host"):
        assert_allowed_url("http://169.254.169.254/latest/meta-data", reg.provider("nse_corporate").allowed_hosts)
    with pytest.raises(CorporateProviderError, match="DTD or ENTITY"):
        validate_xml_no_dtd(b'<?xml version="1.0"?><!DOCTYPE foo><bar/>')

    links = extract_disclosure_links_from_html(
        '<html><body><a href="/investors/Q2FY27_Press_Release.pdf">Q2 FY27 Results PDF</a>'
        '<a href="https://evil.example.com/payload.pdf">Evil</a></body></html>',
        base_url="https://www.airtel.in/about-bharti/equity/results",
        allowed_hosts=reg.provider("official_ir").allowed_hosts,
    )
    assert len(links) == 1
    assert links[0][0] == "https://www.airtel.in/investors/Q2FY27_Press_Release.pdf"

    # Regression check: URL-encoded %2030 in "September%2030,%202026.pdf" must decode to 2026-09-30 (never 2030)
    class _FakeResp:
        status_code = 200
        url = "https://www.jio.com/about/investor-relations/financials/financials-results/"
        text = (
            '<html><body><a href="https://myjiostatic.cdn.jio.com/cms/assets/about/oct-26/'
            'Financial-Results-for-the-quarter-ended-September%2030,%202026.pdf">'
            "Financial%20Results%20September%2030,%202026.pdf</a></body></html>"
        )

    ir_prov = OfficialIrProvider(reg.provider("official_ir"), registry=reg)
    ir_prov._request = lambda *a, **kw: _FakeResp()  # type: ignore[method-assign]
    ir_crawl = ir_prov.crawl_ir_pages(reg.require("jio"))
    assert len(ir_crawl.announcements) == 1
    assert ir_crawl.announcements[0].event_date == date(2026, 9, 30)
    assert ir_crawl.announcements[0].publication_timestamp_utc.year == 2026

    # Simulated 403 session for BSE + authorized CSV/JSON manual import + service persistence
    class Fake403Session:
        def get(self, url, **kwargs):
            return SimpleNamespace(status_code=403, url=url, text="Access Denied", content=b"Access Denied", headers={})

    store = CorporateStore(db_path=tmp_path / "corp.duckdb")
    svc = CorporateService(store=store)
    svc.providers["bse_corporate"].session = Fake403Session()  # type: ignore[assignment]
    bse_health = svc.providers["bse_corporate"].health_check()
    assert bse_health.status == "blocked_403"
    assert bse_health.http_status == 403

    imp = svc.import_bse_rows(
        [
            {
                "SCRIP_CD": "545004",
                "SLONGNAME": "Jio Platforms Limited",
                "NEWSSUB": "Outcome of Board Meeting & Q2 FY27 Unaudited Financial Results",
                "CATEGORYNAME": "Financial Results",
                "DT_TM": "2026-10-30 21:05:00",
                "ATTACHMENTNAME": "jpl_q2fy27.pdf",
                "NEWSID": "bse_jpl_1",
            }
        ]
    )
    assert imp["announcements_imported"] == 1
    assert imp["entities_updated"] == ["jio"]
    assert svc.list_events(entity_key="jio")["total"] == 1

    # EDGAR unconfigured vs explicit test User-Agent
    assert svc.providers["sec_edgar"].health_check().status == "unconfigured"
    ed_prov = svc.providers["sec_edgar"]
    sample_sub = {
        "cik": "0001103838",
        "filings": {
            "recent": {
                "form": ["6-K"],
                "filingDate": ["2026-11-15"],
                "reportDate": ["2026-09-30"],
                "accessionNumber": ["0001103838-26-000042"],
                "primaryDocument": ["icici6k.htm"],
                "primaryDocDescription": ["Q2 FY27 Results Release"],
            }
        },
    }
    ed_prov.user_agent = "QuantourTest test@example.org"
    ed_prov.transport = SimpleNamespace(get=lambda url, **kw: json.dumps(sample_sub).encode("utf-8"))
    ed_res = ed_prov.fetch_entity(reg.require("icici"))
    assert len(ed_res.announcements) == 1
    assert ed_res.announcements[0].normalized_category == "material_disclosure"
    assert ed_res.announcements[0].exchange == "SEC"


def test_event_window_market_analytics_session_holiday_and_excess(tmp_path: Path) -> None:
    # Friday 16:00 IST -> after market close -> next trading session Monday (or Tuesday if Monday holiday)
    after_close = assign_effective_trading_session(datetime(2026, 1, 23, 10, 35, tzinfo=UTC), calendar_id="nse")  # 16:05 IST Fri Jan 23; Jan 26 Mon is Republic Day holiday!
    assert after_close["session_timing"] == "after_close_next_session"
    assert after_close["effective_session_date"] == date(2026, 1, 27)  # skips weekend + Jan 26 holiday!

    # Seed isolated MarketService DB
    mkt_reg = get_instrument_registry()
    hdfc_spec = mkt_reg.require("HDFCBANK.NS")
    bench_spec = mkt_reg.require("^NSEBANK")
    mkt_svc = MarketService(db_path=tmp_path / "mkt.duckdb")
    mkt_svc.ensure_initialized()

    dates_list = pd.bdate_range("2026-01-01", "2026-02-15").date
    bars = []
    bench_bars = []
    px = 1000.0
    bpx = 50000.0
    for idx, d in enumerate(dates_list):
        if d == date(2026, 1, 26):
            continue
        if d == date(2026, 1, 27):
            px = 1050.0  # +5% on T0 vs prev close
        elif d > date(2026, 1, 27):
            px += 5.0
        vol = 500_000.0 if d == date(2026, 1, 27) else 100_000.0
        ts = datetime(d.year, d.month, d.day, 0, 0, tzinfo=UTC)
        bars.append(
            MarketCandleRecord(
                instrument_id=hdfc_spec.instrument_id,
                symbol=hdfc_spec.symbol,
                interval="1d",
                timestamp_utc=ts,
                timestamp_exchange=f"{d.isoformat()}T00:00:00+05:30",
                open=px * 0.99,
                high=px * 1.01,
                low=px * 0.98,
                close=px,
                volume=vol,
                is_provisional=False,
                is_finalized=True,
            )
        )
        bench_bars.append(
            MarketCandleRecord(
                instrument_id=bench_spec.instrument_id,
                symbol=bench_spec.symbol,
                interval="1d",
                timestamp_utc=ts,
                timestamp_exchange=f"{d.isoformat()}T00:00:00+05:30",
                open=bpx,
                high=bpx,
                low=bpx,
                close=bpx,
                volume=1_000_000.0,
                is_provisional=False,
                is_finalized=True,
            )
        )
    mkt_svc.store.upsert_candles(bars + bench_bars)

    corp_svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corp.duckdb"), market_service=mkt_svc)
    corp_svc.ensure_initialized()
    ann = _ann(aid="ev1", pub_utc=datetime(2026, 1, 23, 10, 35, tzinfo=UTC))
    upd, evs, lnks = reconcile_announcements_to_events([ann])
    corp_svc.store.upsert_announcements(upd)
    corp_svc.store.replace_entity_events("hdfc", evs, lnks)

    study = analyze_entity_event_reactions(corp_svc, "hdfc", limit=10)
    assert study["events_with_market_data"] == 1
    rx = study["reactions"][0]
    assert rx["effective_session_date"] == "2026-01-27"
    assert rx["t0_return_pct"] == pytest.approx(5.0, abs=0.05)
    assert rx["relative_volume_t0"] == pytest.approx(5.0, abs=0.1)
    assert rx["excess_t0_return_pct"] == pytest.approx(5.0, abs=0.05)
    assert "not causal attribution" in study["attribution_note"].lower()


def test_xbrl_parsing_duration_isolation_and_doc_rag_pipeline(tmp_path: Path) -> None:
    sample_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
                xmlns:in-capmkt="http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt">
      <xbrli:context id="c_3m">
        <xbrli:entity><xbrli:identifier scheme="http://www.sebi.gov.in">JPL</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_6m">
        <xbrli:entity><xbrli:identifier scheme="http://www.sebi.gov.in">JPL</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:context id="c_inst">
        <xbrli:entity><xbrli:identifier scheme="http://www.sebi.gov.in">JPL</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period>
      </xbrli:context>
      <xbrli:unit id="u_inr"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
      <in-capmkt:RevenueFromOperations contextRef="c_3m" unitRef="u_inr">48810000000</in-capmkt:RevenueFromOperations>
      <in-capmkt:RevenueFromOperations contextRef="c_6m" unitRef="u_inr">95000000000</in-capmkt:RevenueFromOperations>
      <in-capmkt:ProfitLossForPeriod contextRef="c_3m" unitRef="u_inr">4190000000</in-capmkt:ProfitLossForPeriod>
      <in-capmkt:Assets contextRef="c_inst" unitRef="u_inr">2213270000000</in-capmkt:Assets>
    </xbrli:xbrl>
    """
    reg = get_corporate_registry()
    parsed = parse_indian_xbrl_facts(sample_xml, entity=reg.require("jio"), reporting_scope="standalone")
    assert parsed["period_end"] == "2026-09-30"
    assert parsed["mapped_metrics"]["revenue"]["value_inr_crore"] == 4881.0  # strict 3M flow, excludes 6M YTD!
    assert parsed["mapped_metrics"]["total_assets"]["value_inr_crore"] == 221327.0

    # Non-PDF extraction & incremental RAG + duplicate/supersession
    html_file = tmp_path / "jpl_ixbrl.html"
    html_file.write_text("<html><body><h1>Jio Platforms Q2 FY27</h1><p>True5G subscriber expansion and digital platforms revenue growth.</p></body></html>", encoding="utf-8")
    txt, heading = extract_non_pdf_text(html_file, file_format="html")
    assert "True5G" in txt and "HTML" in heading

    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corp.duckdb"))
    svc.ensure_initialized()
    svc.register_manual_ir_document(
        entity_key="jio",
        file_path=html_file,
        title="Jio Platforms Q2 FY27 Results iXBRL",
        reporting_period="2026-Q3",
        reporting_scope="standalone",
        publication_date=date(2026, 10, 30),
    )
    proc = CorporateDocumentProcessor(svc, docs_dir=tmp_path / "docs", index_dir=tmp_path / "idx")
    out = proc.process_documents(entity_key="jio", download_missing=False, rebuild_rag=True)
    assert out["extracted_documents"] == 1
    assert out["rag"]["index_updated"] is True
    assert out["rag"]["total_corporate_chunks"] >= 1

    hits = search_corporate_and_base_rag(
        "True5G subscriber expansion digital platforms",
        entity_key="jio",
        corporate_index_dir=tmp_path / "idx",
        base_index_dir=tmp_path / "missing_base",
    )
    assert hits["citation_count"] >= 1
    assert hits["citations"][0]["has_page_numbers"] is False

    # Re-upserting discovered metadata must preserve already-indexed status!
    re_disc = svc.store.query_documents(entity_id="jio")[0].model_copy(update={"lifecycle_status": "discovered"})
    svc.store.upsert_documents([re_disc])
    assert svc.store.query_documents(entity_id="jio")[0].lifecycle_status == "indexed"

    # Banking XBRL extraction -> IngestionLedger staging -> reconciliation -> approval -> isolated DuckDB promotion
    hdfc_xml_path = tmp_path / "hdfc_standalone.xml"
    hdfc_xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
            xmlns:sebi="http://www.sebi.gov.in/xbrl/2025-01-31/in-capmkt">
  <xbrli:context id="c_3m">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">HDFCBANK</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:context id="c_inst">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">HDFCBANK</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="u_inr"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
  <sebi:Symbol contextRef="c_3m">HDFCBANK</sebi:Symbol>
  <sebi:NatureOfReportStandaloneConsolidated contextRef="c_3m">Standalone</sebi:NatureOfReportStandaloneConsolidated>
  <sebi:InterestEarned contextRef="c_3m" unitRef="u_inr">773600000000</sebi:InterestEarned>
  <sebi:InterestExpended contextRef="c_3m" unitRef="u_inr">427408200000</sebi:InterestExpended>
  <sebi:ProfitLossForThePeriod contextRef="c_3m" unitRef="u_inr">178259000000</sebi:ProfitLossForThePeriod>
  <sebi:Deposits contextRef="c_inst" unitRef="u_inr">28000000000000</sebi:Deposits>
  <sebi:Advances contextRef="c_inst" unitRef="u_inr">25000000000000</sebi:Advances>
</xbrli:xbrl>
""",
        encoding="utf-8",
    )
    iso_db = tmp_path / "isolated_promotion_wh.duckdb"
    staged_res = extract_and_stage_nse_xbrl(
        svc,
        entity_key="hdfc",
        xml_path=hdfc_xml_path,
        reporting_scope="standalone",
        period_end=date(2026, 9, 30),
        stage_to_ledger=True,
        ledger_db_path=tmp_path / "xbrl_ledger.sqlite",
        cache_dir=tmp_path / "xbrl_cache",
        approve_and_promote_to_db=iso_db,
        deployment_policy="owner_full_data",
    )
    assert staged_res["parsed"]["mapped_metrics"]["net_interest_income"]["value_inr_crore"] == pytest.approx(34619.18, rel=1e-3)
    assert staged_res["staging"] is not None
    assert staged_res["staging"]["valid_count"] >= 1
    assert staged_res["staging"]["staged_snapshot_count"] >= 1
    assert staged_res["promotion"] is not None
    assert staged_res["promotion"]["promoted"]["inserted_count"] >= 1
    assert iso_db.exists()


def test_api_mcp_analyst_reports_cli_and_terminal_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = CorporateStore(db_path=tmp_path / "corp_int.duckdb")
    svc = CorporateService(store=store)
    svc.ensure_initialized()
    ann = _ann(aid="ev_api_1", entity_id="hdfc", title="HDFC Bank Q3 FY26 Financial Results and Interim Dividend Rs 13 Per Share")
    upd, evs, lnks = reconcile_announcements_to_events([ann])
    store.upsert_announcements(upd)
    store.replace_entity_events("hdfc", evs, lnks)
    store.upsert_actions(
        reconcile_corporate_actions(
            [
                CorporateActionRecord(
                    action_id="act_1",
                    entity_id="hdfc",
                    company_id="hdfc",
                    action_type="dividend",
                    original_description="Dividend - Rs 13 Per Share",
                    ex_date=date(2026, 6, 19),
                    dividend_amount=13.0,
                    dividend_currency="INR",
                    primary_provider="nse_corporate",
                )
            ]
        )
    )

    monkeypatch.setenv("QUANTOUR_CORPORATE_DB_PATH", str(store.db_path))

    # 1) Public mode hides /api/v1/local/corporate/*
    pub_app = create_app(ApiSettings(deployment_mode="public", cors_origins=["https://quantour.vercel.app"]))
    assert all(getattr(r, "path", None) != "/api/v1/local/corporate/sync" for r in pub_app.routes)
    with TestClient(pub_app) as pub_client:
        assert pub_client.post("/api/v1/local/corporate/sync", json={"entity_id": "hdfc"}).status_code == 404

    # 2) Local mode serves read + loopback local import routes cleanly
    local_app = create_app(ApiSettings(deployment_mode="local"))
    with TestClient(local_app, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as client:
        r_ev = client.get("/api/v1/corporate/events", params={"entity_id": "hdfc"})
        assert r_ev.status_code == 200
        assert r_ev.json()["total"] == 1
        ev_id = r_ev.json()["items"][0]["event_id"]

        r_det = client.get(f"/api/v1/corporate/events/{ev_id}")
        assert r_det.status_code == 200
        assert len(r_det.json()["sources"]) == 1

        r_act = client.get("/api/v1/corporate/actions/hdfc/analytics")
        assert r_act.status_code == 200
        assert r_act.json()["trailing_12m_dps"] == 13.0

        r_bse = client.post(
            "/api/v1/local/corporate/import-bse",
            json={
                "kind": "announcements",
                "default_entity_id": "hdfc",
                "rows": [
                    {
                        "SCRIP_CD": "500180",
                        "NEWSSUB": "BSE Analyst Meet Notice",
                        "CATEGORYNAME": "Analyst Meet",
                        "DT_TM": "2026-12-08 12:00:00",
                    }
                ],
            },
        )
        assert r_bse.status_code == 200
        assert r_bse.json()["announcements_imported"] == 1

        # Corporate Reports endpoints
        assert len(list_corporate_report_templates()) == 5
        r_rpt = client.post("/api/v1/corporate/reports/generate", params={"report_type": "corporate_action_summary", "entity_id": "hdfc"})
        assert r_rpt.status_code == 200
        assert "HDFC Bank" in r_rpt.json()["markdown"]

    # Non-loopback host rejected on local corporate route
    with TestClient(local_app, base_url="http://localhost:8000", client=("198.51.100.5", 5000)) as ext_client:
        assert ext_client.post("/api/v1/local/corporate/sync", json={"entity_id": "hdfc"}).status_code == 404

    # 3) MCP Server: default preserves 11 tools; corporate=True adds all corporate tools
    base_mcp = create_mcp_server()
    corp_mcp = create_mcp_server(local_corporate=True)
    base_names = {t.name for t in asyncio.run(base_mcp.list_tools())}
    corp_names = {t.name for t in asyncio.run(corp_mcp.list_tools())}
    assert "get_corporate_entities" not in base_names
    assert {
        "get_corporate_entities",
        "list_corporate_announcements",
        "list_corporate_events",
        "get_corporate_event_detail",
        "get_earnings_calendar",
        "get_earnings_digest",
        "list_corporate_actions",
        "get_corporate_action_analytics",
        "get_event_market_reactions",
        "search_corporate_documents",
        "get_corporate_coverage_status",
    }.issubset(corp_names)

    # 4) AI Analyst preserves advice refusal & routes corporate questions
    from quantour.ops.maintenance import initialize_local_workspace
    from quantour.ops.paths import default_fundamentals_db_path

    demo_wh_dir = tmp_path / "analyst_demo_wh"
    initialize_local_workspace(data_dir=demo_wh_dir, demo=True)
    demo_wh_db = demo_wh_dir / "processed" / "quantour.duckdb"
    orch = AnalystOrchestrator(local_corporate_enabled=True, corporate_db_path=store.db_path)
    r_advice = orch.answer("Should I buy HDFC Bank stock ahead of its dividend?", db_path=demo_wh_db)
    assert r_advice.status == "abstained"
    assert "investment" in r_advice.interpretation.lower() or "buy/sell" in r_advice.interpretation.lower()
    r_div = orch.answer("Compare dividend history and yields across HDFC Bank, ICICI Bank, and Axis Bank", db_path=demo_wh_db)
    assert r_div.status == "answered"
    assert r_div.results[0]["trailing_12m_dps_inr"] == 13.0

    # 5) CLI corporate commands & report output
    assert cli_main(["corporate", "entities", "--format", "json"]) == 0
    assert cli_main(["corporate", "report", "--type", "corporate_action_summary", "--entity", "hdfc"]) == 0

    # 6) Textual Terminal F9 corporate tab smoke test
    from quantour.terminal.app import QuantourTerminal

    async def _run_tui() -> None:
        transport = httpx.ASGITransport(app=local_app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/v1/") as api_client:
            app = QuantourTerminal(api_client, location="Test")
            async with app.run_test() as pilot:
                await pilot.pause(0.3)
                app.action_view("corporate")
                await pilot.pause(0.5)
                assert app.query_one("#workspaces").active == "corporate"
                assert app.query("#corp-summary")

    asyncio.run(_run_tui())


def test_part2_review_fixes_regression_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    # 1) Standalone vs Consolidated dedup isolation (cross-provider, same period, disjoint attachments)
    a_stand = _ann(
        aid="a_st",
        provider="nse_corporate",
        exchange="NSE",
        title="HDFC Bank Q2 FY27 Financial Results",
        pub_utc=datetime(2026, 10, 17, 12, 0, tzinfo=UTC),
    ).model_copy(
        update={
            "reporting_scope": "standalone",
            "attachments": [AttachmentRef(url="https://nsearchives.nseindia.com/stand.pdf", file_format="pdf", title="Standalone Results")],
        }
    )
    a_cons = _ann(
        aid="a_cn",
        provider="bse_corporate",
        exchange="BSE",
        title="HDFC Bank Q2 FY27 Financial Results",
        pub_utc=datetime(2026, 10, 17, 12, 5, tzinfo=UTC),
    ).model_copy(
        update={
            "reporting_scope": "consolidated",
            "attachments": [AttachmentRef(url="https://www.bseindia.com/cons.pdf", file_format="pdf", title="Consolidated Results")],
        }
    )
    _, split_evs, _ = reconcile_announcements_to_events([a_stand, a_cons])
    assert len(split_evs) == 2

    # 2) HDFC Consolidated digest strictly excludes standalone-only KPIs (NIM, CET1, ROA)
    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corp_rev.duckdb"))
    svc.ensure_initialized()
    from quantour.ops.paths import default_fundamentals_db_path
    if default_fundamentals_db_path().is_file():
        cons_digest = build_earnings_digest(svc, "hdfc", reporting_scope="consolidated")
        assert cons_digest["reporting_scope"] == "hdfc_consolidated"
        assert cons_digest["kpi_changes"], "Expected hdfc_consolidated KPIs from warehouse"
        assert all(k["reporting_scope"] == "hdfc_consolidated" for k in cons_digest["kpi_changes"])
        assert not any(k["metric_id"] in {"net_interest_margin", "cet1_ratio", "roa"} for k in cons_digest["kpi_changes"])

    # 3) Failed announcement fetch + succeeded calendar must NOT advance announcement cursor or mark completed
    prior_cursor = date(2026, 12, 1)
    svc.store.update_cursor("nse_corporate", "hdfc", "announcements", cursor_date=prior_cursor, records_total=10)
    nse_p = svc.providers["nse_corporate"]
    monkeypatch.setattr(nse_p, "fetch_announcements", lambda *a, **kw: (_ for _ in ()).throw(CorporateProviderError("timeout")))
    monkeypatch.setattr(nse_p, "fetch_integrated_filings_and_results", lambda *a, **kw: ([], [], [], 1))
    monkeypatch.setattr(nse_p, "fetch_annual_reports", lambda *a, **kw: ([], [], 1))
    monkeypatch.setattr(nse_p, "fetch_corporate_actions", lambda *a, **kw: ([], [], 1))
    cal_item = EarningsCalendarEventRecord(
        calendar_event_id="cal_test_partial",
        entity_id="hdfc",
        company_id="hdfc",
        event_type="board_meeting",
        title="HDFC Board Meeting Test",
        scheduled_date=date(2026, 12, 15),
        announcement_source="nse_corporate",
    )
    monkeypatch.setattr(nse_p, "fetch_board_meetings_and_calendar", lambda *a, **kw: ([cal_item], [], 1))
    sync_rep = svc.sync_entity("hdfc", providers=["nse_corporate"], from_date=date(2026, 12, 2), to_date=date(2026, 12, 8))
    assert sync_rep["providers"][0]["status"] == "partial"
    assert svc.store.get_cursor("nse_corporate", "hdfc", "announcements") == prior_cursor

    # 4) Missing exact T0 candle must NOT substitute a later session candle as T0
    ev_missing = reconcile_announcements_to_events([_ann(aid="ev_gap", pub_utc=datetime(2026, 1, 23, 10, 35, tzinfo=UTC))])[1][0]
    series_with_gap = [
        (date(2026, 1, 23), {"close": 1000.0, "volume": 100_000.0}),
        # Jan 27 (eff_date / T0) is intentionally absent; Jan 29 is 2 trading sessions later
        (date(2026, 1, 29), {"close": 1080.0, "volume": 200_000.0}),
    ]
    rx_gap = compute_event_window_from_series(ev_missing, symbol="HDFCBANK.NS", industry="banking", entity_series=series_with_gap)
    assert rx_gap["effective_session_date"] == "2026-01-27"
    assert rx_gap["data_available"] is False
    assert rx_gap["t0_date_actual"] is None
    assert rx_gap["t0_return_pct"] is None

    # 5) Earnings pipeline advances releases past 'pending' (sync/process_docs/process_earnings_releases)
    rel_xml = tmp_path / "jpl_rel.xml"
    rel_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
            xmlns:in-capmkt="http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt">
  <xbrli:context id="c3"><xbrli:entity><xbrli:identifier scheme="http://sebi">JPL</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="u"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
  <in-capmkt:RevenueFromOperations contextRef="c3" unitRef="u">48810000000</in-capmkt:RevenueFromOperations>
</xbrli:xbrl>""",
        encoding="utf-8",
    )
    rel_doc = CorporateDocumentRecord(
        document_id="doc_rel_jpl",
        entity_id="jio",
        company_id="jio",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="xbrl",
        title="Jio Q2 FY27 XBRL",
        source_url="https://nsearchives.nseindia.com/corporate/xbrl/jpl_test.xml",
        local_path=str(rel_xml),
        reporting_period="2026-Q3",
        reporting_scope="standalone",
        lifecycle_status="checksum_verified",
    )
    svc.store.upsert_documents([rel_doc])
    svc.store.upsert_earnings_releases(
        [
            EarningsReleaseRecord(
                release_id="er_jpl_test",
                entity_id="jio",
                company_id="jio",
                financial_year="FY2026-27",
                fiscal_quarter="Q2 FY27",
                calendar_period="2026-Q3",
                period_end=date(2026, 9, 30),
                reporting_scope="standalone",
                accounting_standard="Ind AS",
                associated_document_ids=["doc_rel_jpl"],
                extraction_status="discovered",
                ingestion_status="pending",
            )
        ]
    )
    proc_out = CorporateDocumentProcessor(svc, docs_dir=tmp_path / "docs_rel", index_dir=tmp_path / "idx_rel").process_documents(
        entity_key="jio", download_missing=False, rebuild_rag=True
    )
    assert proc_out["earnings_releases"]["updated"] >= 1
    refreshed_rel = svc.store.query_earnings_releases(entity_id="jio", reporting_period="2026-Q3")[0]
    assert refreshed_rel.ingestion_status != "pending"
    assert refreshed_rel.extraction_status == "xbrl_extracted"
    assert refreshed_rel.rag_indexing_status == "indexed"

    # 6) Public / Market-Watch-disabled modes never serve local cached Yahoo prices on corporate routes
    mkt_reg = get_instrument_registry()
    hdfc_spec = mkt_reg.require("HDFCBANK.NS")
    bench_spec = mkt_reg.require("^NSEBANK")
    mkt_db = tmp_path / "local_mkt.duckdb"
    mkt_svc = MarketService(db_path=mkt_db)
    mkt_svc.ensure_initialized()
    ts_jan27 = datetime(2026, 1, 27, 0, 0, tzinfo=UTC)
    ts_jan23 = datetime(2026, 1, 23, 0, 0, tzinfo=UTC)
    mkt_svc.store.upsert_candles(
        [
            MarketCandleRecord(instrument_id=hdfc_spec.instrument_id, symbol=hdfc_spec.symbol, interval="1d", timestamp_utc=ts_jan23, timestamp_exchange="2026-01-23T00:00:00+05:30", open=1000.0, high=1005.0, low=995.0, close=1000.0, volume=100_000.0, is_provisional=False, is_finalized=True),
            MarketCandleRecord(instrument_id=hdfc_spec.instrument_id, symbol=hdfc_spec.symbol, interval="1d", timestamp_utc=ts_jan27, timestamp_exchange="2026-01-27T00:00:00+05:30", open=1010.0, high=1060.0, low=1005.0, close=1050.0, volume=500_000.0, is_provisional=False, is_finalized=True),
            MarketCandleRecord(instrument_id=bench_spec.instrument_id, symbol=bench_spec.symbol, interval="1d", timestamp_utc=ts_jan23, timestamp_exchange="2026-01-23T00:00:00+05:30", open=50000.0, high=50000.0, low=50000.0, close=50000.0, volume=1_000_000.0, is_provisional=False, is_finalized=True),
            MarketCandleRecord(instrument_id=bench_spec.instrument_id, symbol=bench_spec.symbol, interval="1d", timestamp_utc=ts_jan27, timestamp_exchange="2026-01-27T00:00:00+05:30", open=50000.0, high=50000.0, low=50000.0, close=50000.0, volume=1_000_000.0, is_provisional=False, is_finalized=True),
        ]
    )
    monkeypatch.setenv("QUANTOUR_LOCAL_MARKET_DB_PATH", str(mkt_db))
    monkeypatch.setenv("QUANTOUR_CORPORATE_DB_PATH", str(svc.store.db_path))
    ann_ev = _ann(aid="ev_pub_chk", entity_id="hdfc", pub_utc=datetime(2026, 1, 23, 10, 35, tzinfo=UTC))
    u_a, c_e, c_l = reconcile_announcements_to_events([ann_ev])
    svc.store.upsert_announcements(u_a)
    svc.store.replace_entity_events("hdfc", c_e, c_l)
    svc.store.upsert_actions([CorporateActionRecord(action_id="act_pub_1", entity_id="hdfc", company_id="hdfc", action_type="dividend", original_description="Dividend Rs 10", ex_date=date(2026, 6, 19), dividend_amount=10.0, dividend_currency="INR", primary_provider="nse_corporate")])

    pub_app = create_app(ApiSettings(deployment_mode="public", local_market_enabled=False, cors_origins=["https://quantour.vercel.app"]))
    pub_app.dependency_overrides[require_public_bundle] = lambda: None
    with TestClient(pub_app) as pc:
        mr = pc.get("/api/v1/corporate/market-reactions/hdfc")
        assert mr.status_code == 200
        assert mr.json()["events_with_market_data"] == 0
        assert mr.json()["reactions"][0]["prev_close"] is None
        assert mr.json()["reactions"][0]["t0_close"] is None
        ev_det = pc.get(f"/api/v1/corporate/events/{c_e[0].event_id}")
        assert ev_det.status_code == 200
        assert ev_det.json()["market_reaction"]["t0_close"] is None
        act_res = pc.get("/api/v1/corporate/actions/hdfc/analytics")
        assert act_res.status_code == 200
        assert act_res.json()["reference_price"] is None
        assert act_res.json()["trailing_dividend_yield_pct"] is None

    # Local mode with local_market_enabled=False must also block cached market prices
    loc_nomkt = create_app(ApiSettings(deployment_mode="local", local_market_enabled=False))
    with TestClient(loc_nomkt) as lc:
        mr2 = lc.get("/api/v1/corporate/market-reactions/hdfc")
        assert mr2.status_code == 200
        assert mr2.json()["events_with_market_data"] == 0
        assert mr2.json()["reactions"][0]["t0_close"] is None

    # Local mode with local_market_enabled=True DOES use the local cached HDFC closes for loopback requests,
    # while blocking non-loopback IPs, forwarded proxy headers, non-loopback Host/Origin!
    loc_mkt = create_app(ApiSettings(deployment_mode="local", local_market_enabled=True))
    with TestClient(loc_mkt, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as lm:
        mr3 = lm.get("/api/v1/corporate/market-reactions/hdfc")
        assert mr3.status_code == 200
        assert mr3.headers.get("cache-control") == "private, no-store"
        assert mr3.json()["events_with_market_data"] == 1
        assert mr3.json()["reactions"][0]["t0_close"] == 1050.0
        act3 = lm.get("/api/v1/corporate/actions/hdfc/analytics")
        assert act3.status_code == 200
        assert act3.headers.get("cache-control") == "private, no-store"
        assert act3.json()["reference_price"] == 1050.0

        # Proxy forwarded header on loopback request must withhold cached prices
        mr_fwd = lm.get("/api/v1/corporate/market-reactions/hdfc", headers={"X-Forwarded-For": "203.0.113.10"})
        assert mr_fwd.status_code == 200
        assert mr_fwd.json()["events_with_market_data"] == 0
        assert mr_fwd.json()["reactions"][0]["t0_close"] is None

        # Non-loopback Origin header on loopback request must withhold cached prices
        mr_orig = lm.get("/api/v1/corporate/market-reactions/hdfc", headers={"Origin": "https://evil.example.com"})
        assert mr_orig.status_code == 200
        assert mr_orig.json()["reactions"][0]["t0_close"] is None

    with TestClient(loc_mkt, base_url="http://localhost:8000", client=("198.51.100.5", 5000)) as ext_lm:
        mr_ext = ext_lm.get("/api/v1/corporate/market-reactions/hdfc")
        assert mr_ext.status_code == 200
        assert mr_ext.json()["events_with_market_data"] == 0
        assert mr_ext.json()["reactions"][0]["t0_close"] is None
        act_ext = ext_lm.get("/api/v1/corporate/actions/hdfc/analytics")
        assert act_ext.status_code == 200
        assert act_ext.json()["reference_price"] is None

    # 7) coverage_summary fast CTE performance under multi-row data
    t_start = time.perf_counter()
    cov = svc.coverage_summary()
    t_elapsed = time.perf_counter() - t_start
    assert t_elapsed < 1.0
    assert cov["storage_ready"] is True


def test_part2_recheck_5_fixes_regression_suite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # --- 1) Differing/revised XBRL filings must NOT be marked verified_in_warehouse ---
    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corp_recheck.duckdb"))
    svc.ensure_initialized()

    # Fake Banking XBRL for HDFC 2026-Q3 standalone with figures deviating heavily from quantour.duckdb
    rev_xml = tmp_path / "hdfc_revised_diff.xml"
    rev_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
            xmlns:in-b="http://www.sebi.gov.in/xbrl/2026-01-31/in-b">
  <xbrli:context id="c_flow"><xbrli:entity><xbrli:identifier scheme="http://sebi">HDFCBANK</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="u"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
  <in-b:Symbol contextRef="c_flow">HDFCBANK</in-b:Symbol>
  <in-b:NatureOfReportStandaloneConsolidated contextRef="c_flow">Standalone</in-b:NatureOfReportStandaloneConsolidated>
  <in-b:InterestEarned contextRef="c_flow" unitRef="u">123450000000</in-b:InterestEarned>
  <in-b:InterestExpended contextRef="c_flow" unitRef="u">50000000000</in-b:InterestExpended>
  <in-b:ProfitLossForThePeriod contextRef="c_flow" unitRef="u">25000000000</in-b:ProfitLossForThePeriod>
</xbrli:xbrl>""",
        encoding="utf-8",
    )
    rev_doc = CorporateDocumentRecord(
        document_id="doc_hdfc_rev",
        entity_id="hdfc",
        company_id="hdfc",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="xbrl",
        title="HDFC Q2 FY27 Revised Standalone XBRL",
        source_url="https://nsearchives.nseindia.com/corporate/xbrl/hdfc_rev_test.xml",
        local_path=str(rev_xml),
        reporting_period="2026-Q3",
        reporting_scope="standalone",
        lifecycle_status="checksum_verified",
    )
    svc.store.upsert_documents([rev_doc])
    svc.store.upsert_earnings_releases(
        [
            EarningsReleaseRecord(
                release_id="er_hdfc_rev",
                entity_id="hdfc",
                company_id="hdfc",
                financial_year="FY2026-27",
                fiscal_quarter="Q2 FY27",
                calendar_period="2026-Q3",
                period_end=date(2026, 9, 30),
                reporting_scope="standalone",
                revision_status="revised",
                accounting_standard="Indian GAAP",
                associated_document_ids=["doc_hdfc_rev"],
                extraction_status="discovered",
                ingestion_status="pending",
            )
        ]
    )
    from quantour.ops.paths import default_fundamentals_db_path

    if default_fundamentals_db_path().is_file():
        rev_out = process_earnings_releases(
            svc,
            entity_key="hdfc",
            download_xbrl=False,
            stage_to_ledger=True,
            ledger_db_path=tmp_path / "rev_ledger.db",
            cache_dir=tmp_path / "prov_cache",
            only_pending=False,
        )
        assert rev_out["verified_in_warehouse"] == 0
        rev_rel = svc.store.query_earnings_releases(entity_id="hdfc", reporting_period="2026-Q3")[0]
        assert rev_rel.ingestion_status != "verified_in_warehouse"
        assert rev_rel.ingestion_status == "restatement_or_conflict_needs_review"

    # --- 2) Outage of BOTH NSE results feeds must mark partial and NOT advance checkpoint ---
    prior_cursor = date(2026, 12, 1)
    svc.store.update_cursor("nse_corporate", "hdfc", "announcements", cursor_date=prior_cursor, records_total=10)
    svc.store.update_cursor("nse_corporate", "hdfc", "financial_results", cursor_date=prior_cursor, records_total=5)
    nse_p = svc.providers["nse_corporate"]
    monkeypatch.setattr(nse_p, "fetch_announcements", lambda *a, **kw: ([], [], 1))

    def _mock_get_json(path: str, params: dict[str, Any] | None = None) -> Any:
        if "integrated-filing-results" in path or "corporates-financial-results" in path:
            raise CorporateProviderError(f"NSE feed outage on {path}")
        if "annual-reports" in path:
            return {"data": []}
        if "corporates-corporateActions" in path:
            return []
        if "corporates-board-meetings" in path:
            return []
        return {}

    monkeypatch.setattr(nse_p, "_get_json", _mock_get_json)
    sync_rep = svc.sync_entity("hdfc", providers=["nse_corporate"], from_date=date(2026, 12, 2), to_date=date(2026, 12, 8))
    assert sync_rep["providers"][0]["status"] == "partial"
    assert svc.store.get_cursor("nse_corporate", "hdfc", "announcements") == prior_cursor
    assert svc.store.get_cursor("nse_corporate", "hdfc", "financial_results") == prior_cursor

    # --- 3) Strict adjacent-quarter QoQ comparisons in build_earnings_digest ---
    if default_fundamentals_db_path().is_file():
        for eid in ("hdfc", "axis"):
            cons_dig = build_earnings_digest(svc, eid, reporting_scope="consolidated")
            by_mid = {k["metric_id"]: k for k in cons_dig["kpi_changes"]}
            # Deposits and advances exist in 2026-Q3 and 2026-Q1 while 2026-Q2 is missing -> QoQ MUST be None
            assert by_mid["deposits"]["latest_period"] == "2026-Q3"
            assert by_mid["deposits"]["qoq_baseline_period"] is None
            assert by_mid["deposits"]["qoq_change_pct"] is None
            assert by_mid["deposits"]["qoq_change_abs"] is None
            assert by_mid["advances"]["latest_period"] == "2026-Q3"
            assert by_mid["advances"]["qoq_baseline_period"] is None
            assert by_mid["advances"]["qoq_change_pct"] is None
            # NII has 2026-Q2 present -> valid adjacent QoQ computed
            assert by_mid["net_interest_income"]["qoq_baseline_period"] == "2026-Q2"
            assert by_mid["net_interest_income"]["qoq_change_pct"] is not None

    # --- 5) Provisional candles cannot serve as unlabelled finalized T0 close/return ---
    ev_prov = reconcile_announcements_to_events([_ann(aid="ev_prov_t0", entity_id="hdfc", pub_utc=datetime(2026, 1, 23, 10, 35, tzinfo=UTC))])[1][0]
    prov_series = [
        (date(2026, 1, 23), {"close": 1000.0, "volume": 100_000.0, "is_provisional": False}),
        (date(2026, 1, 27), {"close": 1050.0, "volume": 200_000.0, "is_provisional": True}),
    ]
    rx_default = compute_event_window_from_series(ev_prov, symbol="HDFCBANK.NS", industry="banking", entity_series=prov_series)
    assert rx_default["data_available"] is False
    assert rx_default["t0_close"] is None
    assert rx_default["t0_return_pct"] is None
    assert rx_default["t0_is_provisional"] is True
    assert rx_default["price_status"] == "provisional_withheld"
    assert "provisional" in rx_default["attribution_note"].lower()

    rx_explicit = compute_event_window_from_series(
        ev_prov,
        symbol="HDFCBANK.NS",
        industry="banking",
        entity_series=prov_series,
        allow_provisional=True,
    )
    assert rx_explicit["data_available"] is True
    assert rx_explicit["t0_close"] == 1050.0
    assert rx_explicit["t0_return_pct"] == 5.0
    assert rx_explicit["t0_is_provisional"] is True
    assert rx_explicit["has_provisional_prices"] is True
    assert rx_explicit["price_status"] == "provisional"
    assert "provisional" in rx_explicit["attribution_note"].lower()

    # Route-level check with provisional candle stored in local MarketService DB
    mkt_reg = get_instrument_registry()
    hdfc_spec = mkt_reg.require("HDFCBANK.NS")
    mkt_prov_db = tmp_path / "mkt_prov.duckdb"
    mkt_svc = MarketService(db_path=mkt_prov_db)
    mkt_svc.ensure_initialized()
    mkt_svc.store.upsert_candles(
        [
            MarketCandleRecord(instrument_id=hdfc_spec.instrument_id, symbol=hdfc_spec.symbol, interval="1d", timestamp_utc=datetime(2026, 1, 23, 0, 0, tzinfo=UTC), timestamp_exchange="2026-01-23T00:00:00+05:30", open=1000.0, high=1005.0, low=995.0, close=1000.0, volume=100_000.0, is_provisional=False, is_finalized=True),
            MarketCandleRecord(instrument_id=hdfc_spec.instrument_id, symbol=hdfc_spec.symbol, interval="1d", timestamp_utc=datetime(2026, 1, 27, 0, 0, tzinfo=UTC), timestamp_exchange="2026-01-27T00:00:00+05:30", open=1010.0, high=1060.0, low=1005.0, close=1050.0, volume=200_000.0, is_provisional=True, is_finalized=False),
        ]
    )
    _, prov_evs, _ = reconcile_announcements_to_events([_ann(aid="ev_api_prov", entity_id="hdfc", pub_utc=datetime(2026, 1, 23, 10, 35, tzinfo=UTC))])
    svc.store.replace_entity_events("hdfc", prov_evs, [])
    monkeypatch.setenv("QUANTOUR_LOCAL_MARKET_DB_PATH", str(mkt_prov_db))
    monkeypatch.setenv("QUANTOUR_CORPORATE_DB_PATH", str(svc.store.db_path))
    app_prov = create_app(ApiSettings(deployment_mode="local", local_market_enabled=True))
    with TestClient(app_prov, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as pc:
        r_prov = pc.get("/api/v1/corporate/market-reactions/hdfc")
        assert r_prov.status_code == 200
        rx0 = r_prov.json()["reactions"][0]
        assert rx0["data_available"] is False
        assert rx0["t0_close"] is None
        assert rx0["t0_return_pct"] is None
        assert rx0["t0_is_provisional"] is True
        assert rx0["price_status"] == "provisional_withheld"


@pytest.mark.parametrize(
    ("download_on_first_run", "first_status"),
    [(True, "download_failed"), (False, "awaiting_download")],
)
def test_earnings_queue_retries_xbrl_in_default_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    download_on_first_run: bool,
    first_status: str,
) -> None:
    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corporate.duckdb"))
    svc.ensure_initialized()
    filing_url = "https://nsearchives.nseindia.com/corporate/xbrl/jpl_retry.xml"
    release = EarningsReleaseRecord(
        release_id="jpl_retry", entity_id="jio", company_id="jio", financial_year="FY2026-27",
        fiscal_quarter="Q2 FY27", calendar_period="2026-Q3", period_end=date(2026, 9, 30),
        reporting_scope="standalone", accounting_standard="Ind AS", source_provenance=[{"xbrl": filing_url}],
    )
    svc.store.upsert_earnings_releases([release])

    filing = b"""<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
        xmlns:sebi="http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt">
      <xbrli:context id="quarter">
        <xbrli:entity><xbrli:identifier scheme="http://sebi">JPL</xbrli:identifier></xbrli:entity>
        <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period>
      </xbrli:context>
      <xbrli:unit id="inr"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
      <sebi:RevenueFromOperations contextRef="quarter" unitRef="inr">48810000000</sebi:RevenueFromOperations>
    </xbrli:xbrl>"""
    attempts: list[str] = []
    provider_available = False

    def download(url: str, *, is_xml: bool) -> tuple[bytes, str]:
        assert is_xml
        attempts.append(url)
        if not provider_available:
            raise CorporateProviderError(f"temporary XBRL timeout on attempt {len(attempts)}")
        return filing, sha256(filing).hexdigest()

    monkeypatch.setattr(svc.providers["nse_corporate"], "download_document_bytes", download)

    first = process_earnings_releases(
        svc, entity_key="jio", download_xbrl=download_on_first_run, stage_to_ledger=False,
        target_db_path=tmp_path / "warehouse.duckdb", xbrl_dir=tmp_path / "xbrl", limit=1,
    )
    assert first["statuses"] == {first_status: 1}
    assert attempts == ([filing_url] if download_on_first_run else [])

    if download_on_first_run:
        for _ in range(6):
            retry = process_earnings_releases(
                svc, entity_key="jio", stage_to_ledger=False,
                target_db_path=tmp_path / "warehouse.duckdb", xbrl_dir=tmp_path / "xbrl", limit=1,
            )
            assert retry["statuses"] == {"download_failed": 1}
        stored = svc.store.query_earnings_releases(entity_id="jio")[0]
        assert stored.source_provenance[0] == {"xbrl": filing_url}
        assert len(stored.source_provenance) == 2
    prior_attempts = len(attempts)

    provider_available = True
    second = process_earnings_releases(
        svc, entity_key="jio", stage_to_ledger=False,
        target_db_path=tmp_path / "warehouse.duckdb", xbrl_dir=tmp_path / "xbrl", limit=1,
    )
    assert second["statuses"] == {"extracted_needs_review": 1}
    assert svc.store.query_earnings_releases(entity_id="jio")[0].extraction_status == "xbrl_extracted"
    assert attempts == [filing_url] * (prior_attempts + 1)
    assert process_earnings_releases(svc, entity_key="jio", limit=1)["evaluated"] == 0


def test_earnings_queue_filters_before_limit_and_prioritizes_pending(tmp_path: Path) -> None:
    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corporate.duckdb"))
    svc.ensure_initialized()
    pending = EarningsReleaseRecord(
        release_id="old_pending", entity_id="jio", company_id="jio", financial_year="FY2026-27",
        fiscal_quarter="Q1 FY27", calendar_period="2026-Q2", period_end=date(2026, 6, 30),
        reporting_scope="standalone", accounting_standard="Ind AS",
    )
    retry = pending.model_copy(update={
        "release_id": "needs_retry", "calendar_period": "2026-Q3", "period_end": date(2026, 9, 30),
        "ingestion_status": "download_failed", "extraction_status": "xbrl_download_failed",
    })
    completed = pending.model_copy(update={
        "release_id": "newest_completed", "calendar_period": "2026-Q4", "period_end": date(2026, 12, 31),
        "ingestion_status": "verified_in_warehouse", "extraction_status": "xbrl_extracted",
    })
    svc.store.upsert_earnings_releases([pending, retry, completed])

    assert svc.store.query_earnings_releases(entity_id="jio", limit=1) == [completed]
    result = process_earnings_releases(
        svc, entity_key="jio", download_xbrl=False, target_db_path=tmp_path / "warehouse.duckdb", limit=1,
    )
    assert result["statuses"] == {"manual_review_needed": 1}
    assert {
        r.release_id: r.ingestion_status for r in svc.store.query_earnings_releases(entity_id="jio")
    } == {
        "old_pending": "manual_review_needed", "needs_retry": "download_failed",
        "newest_completed": "verified_in_warehouse",
    }


def test_failed_or_empty_revision_does_not_supersede_valid_indexed_document(tmp_path: Path) -> None:
    from quantour.corporate.documents import CorporateDocumentProcessor
    from quantour.corporate.models import CorporateDocumentRecord

    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corporate.duckdb"))
    svc.ensure_initialized()
    proc = CorporateDocumentProcessor(svc, index_dir=tmp_path / "corp_idx")

    orig_html = tmp_path / "v1.html"
    orig_html.write_text("<html><body><p>Valid original Q2 FY27 standalone revenue Rs 12000 crore.</p></body></html>", encoding="utf-8")
    v1 = CorporateDocumentRecord(
        document_id="doc_v1",
        entity_id="jio",
        company_id="jio",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Jio Financial Results Q2 FY27",
        reporting_period="2026-Q3",
        source_url="https://example.com/v1.html",
        local_path=str(orig_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([v1])
    res1 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res1["extracted_documents"] == 1
    assert svc.store.query_documents(entity_id="jio")[0].lifecycle_status == "indexed"

    # Corrupt/empty revision must fail without superseding v1
    bad_pdf = tmp_path / "bad_rev.pdf"
    bad_pdf.write_bytes(b"not a valid pdf")
    bad_rev = CorporateDocumentRecord(
        document_id="doc_bad_rev",
        entity_id="jio",
        company_id="jio",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="pdf",
        title="Revised Jio Financial Results Q2 FY27",
        reporting_period="2026-Q3",
        source_url="https://example.com/bad_rev.pdf",
        local_path=str(bad_pdf),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([bad_rev])
    res2 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res2["failed_documents"] == 1
    assert res2["superseded_documents"] == 0
    docs_after_bad = {d.document_id: d for d in svc.store.query_documents(entity_id="jio")}
    assert docs_after_bad["doc_v1"].lifecycle_status == "indexed"
    assert docs_after_bad["doc_bad_rev"].lifecycle_status == "failed"

    # Byte-identical duplicate even with "Corrigendum" in title must become duplicate and keep v1 indexed
    dup_html = tmp_path / "dup.html"
    dup_html.write_text(orig_html.read_text(encoding="utf-8"), encoding="utf-8")
    dup_rev = CorporateDocumentRecord(
        document_id="doc_dup_rev",
        entity_id="jio",
        company_id="jio",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Corrigendum Jio Financial Results Q2 FY27",
        reporting_period="2026-Q3",
        source_url="https://example.com/dup.html",
        local_path=str(dup_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([dup_rev])
    res3 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res3["duplicates_skipped"] == 1
    assert res3["superseded_documents"] == 0
    assert {d.document_id: d.lifecycle_status for d in svc.store.query_documents(entity_id="jio")}["doc_v1"] == "indexed"

    # Valid revised filing cleanly supersedes v1 and becomes indexed
    good_html = tmp_path / "good_rev.html"
    good_html.write_text("<html><body><p>Revised Q2 FY27 revenue restated to Rs 12150 crore.</p></body></html>", encoding="utf-8")
    good_rev = CorporateDocumentRecord(
        document_id="doc_good_rev",
        entity_id="jio",
        company_id="jio",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Jio Financial Results Q2 FY27 (Restated)",
        reporting_period="2026-Q3",
        source_url="https://example.com/good_rev.html",
        local_path=str(good_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([good_rev])
    res4 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res4["extracted_documents"] == 1
    assert res4["superseded_documents"] == 1
    final_docs = {d.document_id: d for d in svc.store.query_documents(entity_id="jio")}
    assert final_docs["doc_v1"].lifecycle_status == "superseded"
    assert final_docs["doc_good_rev"].lifecycle_status == "indexed"
    assert final_docs["doc_good_rev"].supersedes_document_id == "doc_v1"


def test_standalone_revision_does_not_supersede_consolidated_filing(tmp_path: Path) -> None:
    from quantour.corporate.documents import CorporateDocumentProcessor
    from quantour.corporate.models import CorporateDocumentRecord

    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corporate.duckdb"))
    svc.ensure_initialized()
    proc = CorporateDocumentProcessor(svc, index_dir=tmp_path / "corp_idx")

    cons_html = tmp_path / "cons.html"
    cons_html.write_text("<html><body><p>Consolidated revenue Rs 25000 crore.</p></body></html>", encoding="utf-8")
    cons_doc = CorporateDocumentRecord(
        document_id="doc_cons_v1",
        entity_id="hdfc",
        company_id="hdfc_bank",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Consolidated Financial Results Q3 FY27",
        reporting_period="2026-Q4",
        reporting_scope="consolidated",
        source_url="https://example.com/cons.html",
        local_path=str(cons_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([cons_doc])
    res1 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res1["extracted_documents"] == 1

    # Standalone revision with matching period & document_type (both explicit and title-inferred scope) must NOT supersede consolidated
    std_html = tmp_path / "std_rev.html"
    std_html.write_text("<html><body><p>Revised Standalone revenue Rs 18000 crore.</p></body></html>", encoding="utf-8")
    std_rev = CorporateDocumentRecord(
        document_id="doc_std_rev",
        entity_id="hdfc",
        company_id="hdfc_bank",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Standalone Financial Results Q3 FY27",
        reporting_period="2026-Q4",
        reporting_scope="unknown",
        source_url="https://example.com/std_rev.html",
        local_path=str(std_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([std_rev])
    res2 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res2["extracted_documents"] == 1
    assert res2["superseded_documents"] == 0
    docs_mid = {d.document_id: d for d in svc.store.query_documents(entity_id="hdfc")}
    assert docs_mid["doc_cons_v1"].lifecycle_status == "indexed"
    assert docs_mid["doc_std_rev"].lifecycle_status == "indexed"
    assert docs_mid["doc_std_rev"].supersedes_document_id is None

    # Consolidated revision DOES supersede only the consolidated filing, leaving standalone indexed
    cons_rev_html = tmp_path / "cons_rev.html"
    cons_rev_html.write_text("<html><body><p>Revised Consolidated revenue restated to Rs 25150 crore.</p></body></html>", encoding="utf-8")
    cons_rev = CorporateDocumentRecord(
        document_id="doc_cons_rev",
        entity_id="hdfc",
        company_id="hdfc_bank",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Consolidated Financial Results Q3 FY27",
        reporting_period="2026-Q4",
        reporting_scope="consolidated",
        source_url="https://example.com/cons_rev.html",
        local_path=str(cons_rev_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([cons_rev])
    res3 = proc.process_documents(download_missing=False, process_earnings=False)
    assert res3["extracted_documents"] == 1
    assert res3["superseded_documents"] == 1
    docs_end = {d.document_id: d for d in svc.store.query_documents(entity_id="hdfc")}
    assert docs_end["doc_cons_v1"].lifecycle_status == "superseded"
    assert docs_end["doc_cons_rev"].lifecycle_status == "indexed"
    assert docs_end["doc_cons_rev"].supersedes_document_id == "doc_cons_v1"
    assert docs_end["doc_std_rev"].lifecycle_status == "indexed"


def test_explicit_cross_scope_link_blocked_and_same_batch_revision_hides_original_from_search(
    tmp_path: Path,
) -> None:
    from quantour.corporate.documents import CorporateDocumentProcessor, search_corporate_and_base_rag
    from quantour.corporate.models import CorporateDocumentRecord
    from quantour.rag.index_store import load_index

    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corporate.duckdb"))
    svc.ensure_initialized()
    proc = CorporateDocumentProcessor(svc, index_dir=tmp_path / "corp_idx")

    # 1. Explicit supersedes_document_id from standalone revision pointing to consolidated filing must be ignored
    cons_html = tmp_path / "cons_base.html"
    cons_html.write_text("<html><body><p>Consolidated Base Filing Q1 FY27 token_cons_keep.</p></body></html>", encoding="utf-8")
    cons_base = CorporateDocumentRecord(
        document_id="doc_cons_base",
        entity_id="hdfc",
        company_id="hdfc_bank",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Consolidated Financial Results Q1 FY27",
        reporting_period="2026-Q2",
        reporting_scope="consolidated",
        source_url="https://example.com/cons_base.html",
        local_path=str(cons_html),
        lifecycle_status="discovered",
    )
    std_explicit_html = tmp_path / "std_explicit.html"
    std_explicit_html.write_text("<html><body><p>Standalone Revised Filing Q1 FY27 token_std_only.</p></body></html>", encoding="utf-8")
    std_explicit = CorporateDocumentRecord(
        document_id="doc_std_explicit",
        entity_id="hdfc",
        company_id="hdfc_bank",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Standalone Financial Results Q1 FY27",
        reporting_period="2026-Q2",
        reporting_scope="standalone",
        supersedes_document_id="doc_cons_base",
        source_url="https://example.com/std_explicit.html",
        local_path=str(std_explicit_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([cons_base, std_explicit])
    res_scope = proc.process_documents(download_missing=False, process_earnings=False)
    assert res_scope["superseded_documents"] == 0
    docs_scope = {d.document_id: d for d in svc.store.query_documents(entity_id="hdfc")}
    assert docs_scope["doc_cons_base"].lifecycle_status == "indexed"
    assert docs_scope["doc_std_explicit"].lifecycle_status == "indexed"
    assert docs_scope["doc_std_explicit"].supersedes_document_id is None

    # 2. Original and revision arriving in the SAME batch (even reversed order): original must be superseded and excluded from search
    orig_batch_html = tmp_path / "orig_batch.html"
    orig_batch_html.write_text(
        "<html><body><p>Original Airtel Q4 Results with ObsoleteOriginalTerm revenue 100 crore.</p></body></html>",
        encoding="utf-8",
    )
    rev_batch_html = tmp_path / "rev_batch.html"
    rev_batch_html.write_text(
        "<html><body><p>Revised Airtel Consolidated Q4 Results with RestatedRevisedTerm revenue 105 crore.</p></body></html>",
        encoding="utf-8",
    )
    orig_batch = CorporateDocumentRecord(
        document_id="doc_batch_orig",
        entity_id="airtel",
        company_id="bharti_airtel",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Airtel Consolidated Financial Results Q4 FY27",
        reporting_period="2026-Q4",
        reporting_scope="consolidated",
        source_url="https://example.com/orig_batch.html",
        local_path=str(orig_batch_html),
        lifecycle_status="discovered",
    )
    rev_batch = CorporateDocumentRecord(
        document_id="doc_batch_rev",
        entity_id="airtel",
        company_id="bharti_airtel",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Consolidated Financial Results Q4 FY27",
        reporting_period="2026-Q4",
        reporting_scope="consolidated",
        source_url="https://example.com/rev_batch.html",
        local_path=str(rev_batch_html),
        lifecycle_status="discovered",
    )
    # Insert revision BEFORE original to prove order-independent same-batch supersession
    svc.store.upsert_documents([rev_batch, orig_batch])
    res_batch = proc.process_documents(download_missing=False, process_earnings=False)
    assert res_batch["superseded_documents"] == 1
    airtel_docs = {d.document_id: d for d in svc.store.query_documents(entity_id="airtel")}
    assert airtel_docs["doc_batch_orig"].lifecycle_status == "superseded"
    assert airtel_docs["doc_batch_rev"].lifecycle_status == "indexed"
    assert airtel_docs["doc_batch_rev"].supersedes_document_id == "doc_batch_orig"

    idx = load_index(proc.index_dir, load_vectors=False)
    assert {c.source_id for c in idx.chunks if "batch" in c.source_id} == {"doc_batch_rev"}
    obsolete_hits = search_corporate_and_base_rag(
        "ObsoleteOriginalTerm",
        entity_key="airtel",
        corporate_index_dir=proc.index_dir,
        base_index_dir=tmp_path / "no_base_idx",
        top_k=5,
    )
    assert obsolete_hits["citations"] == []
    revised_hits = search_corporate_and_base_rag(
        "RestatedRevisedTerm",
        entity_key="airtel",
        corporate_index_dir=proc.index_dir,
        base_index_dir=tmp_path / "no_base_idx",
        top_k=5,
    )
    assert [h["source_id"] for h in revised_hits["citations"]] == ["doc_batch_rev"]


def test_rediscovery_preserves_superseded_and_unreadable_index_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from quantour.corporate import documents as corp_docs_mod
    from quantour.corporate.documents import CorporateDocumentProcessor, search_corporate_and_base_rag
    from quantour.corporate.models import CorporateDocumentRecord

    # 1. Re-upserting an unchanged discovered copy after supersession must NOT revive it into search
    svc = CorporateService(store=CorporateStore(db_path=tmp_path / "corp_rediscover.duckdb"))
    svc.ensure_initialized()
    proc = CorporateDocumentProcessor(svc, index_dir=tmp_path / "corp_idx_rediscover")

    v1_html = tmp_path / "r_v1.html"
    v1_html.write_text("<html><body><p>Initial Airtel Disclosure OldSignalTokenQ1.</p></body></html>", encoding="utf-8")
    v2_html = tmp_path / "r_v2.html"
    v2_html.write_text("<html><body><p>Revised Airtel Disclosure NewSignalTokenQ1.</p></body></html>", encoding="utf-8")

    orig_rec = CorporateDocumentRecord(
        document_id="doc_redisc_v1",
        entity_id="airtel",
        company_id="bharti_airtel",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Airtel Consolidated Financial Results Q1 FY27",
        reporting_period="2026-Q2",
        reporting_scope="consolidated",
        source_url="https://example.com/r_v1.html",
        local_path=str(v1_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([orig_rec])
    proc.process_documents(download_missing=False, process_earnings=False)

    rev_rec = CorporateDocumentRecord(
        document_id="doc_redisc_v2",
        entity_id="airtel",
        company_id="bharti_airtel",
        provider="nse_corporate",
        document_type="financial_results",
        file_format="html",
        title="Revised Consolidated Financial Results Q1 FY27",
        reporting_period="2026-Q2",
        reporting_scope="consolidated",
        source_url="https://example.com/r_v2.html",
        local_path=str(v2_html),
        lifecycle_status="discovered",
    )
    svc.store.upsert_documents([rev_rec])
    res_rev = proc.process_documents(download_missing=False, process_earnings=False)
    assert res_rev["superseded_documents"] == 1

    # Also verify skipped/duplicate rows keep their status and error_message on rediscovery
    skip_rec = CorporateDocumentRecord(
        document_id="doc_skip_keep",
        entity_id="airtel",
        company_id="bharti_airtel",
        provider="nse_corporate",
        document_type="other",
        file_format="pdf",
        title="Routine Update",
        source_url="https://example.com/skip.pdf",
        lifecycle_status="skipped",
        error_message="Non-priority disclosure skipped.",
    )
    svc.store.upsert_documents([skip_rec])

    # Routine provider rediscovery replays orig_rec & skip_rec as "discovered"
    svc.store.upsert_documents([orig_rec, skip_rec.model_copy(update={"lifecycle_status": "discovered", "error_message": None})])
    after_replay = {d.document_id: d for d in svc.store.query_documents(entity_id="airtel")}
    assert after_replay["doc_redisc_v1"].lifecycle_status == "superseded"
    assert after_replay["doc_skip_keep"].lifecycle_status == "skipped"
    assert after_replay["doc_skip_keep"].error_message == "Non-priority disclosure skipped."

    res_next = proc.process_documents(download_missing=False, process_earnings=False)
    assert res_next["candidates_evaluated"] == 0
    assert (
        search_corporate_and_base_rag(
            "OldSignalTokenQ1",
            entity_key="airtel",
            corporate_index_dir=proc.index_dir,
            base_index_dir=tmp_path / "no_base",
        )["citations"]
        == []
    )
    assert [
        c["source_id"]
        for c in search_corporate_and_base_rag(
            "NewSignalTokenQ1",
            entity_key="airtel",
            corporate_index_dir=proc.index_dir,
            base_index_dir=tmp_path / "no_base",
        )["citations"]
    ] == ["doc_redisc_v2"]

    # 2. Unreadable existing corporate index must fail closed rather than overwriting existing chunks with only the new batch
    svc2 = CorporateService(store=CorporateStore(db_path=tmp_path / "corp_failclosed.duckdb"))
    svc2.ensure_initialized()
    proc2 = CorporateDocumentProcessor(svc2, index_dir=tmp_path / "corp_idx_failclosed")

    a_html = tmp_path / "filing_a.html"
    a_html.write_text("<html><body><p>First Indexed Filing UniqueAlphaToken901.</p></body></html>", encoding="utf-8")
    b_html = tmp_path / "filing_b.html"
    b_html.write_text("<html><body><p>Second Batch Filing UniqueBetaToken902.</p></body></html>", encoding="utf-8")

    svc2.store.upsert_documents(
        [
            CorporateDocumentRecord(
                document_id="doc_fc_a",
                entity_id="hdfc",
                company_id="hdfc_bank",
                provider="nse_corporate",
                document_type="financial_results",
                file_format="html",
                title="HDFC Consolidated Filing A",
                reporting_period="2026-Q2",
                reporting_scope="consolidated",
                source_url="https://example.com/a.html",
                local_path=str(a_html),
                lifecycle_status="discovered",
            )
        ]
    )
    res_a = proc2.process_documents(download_missing=False, process_earnings=False)
    assert res_a["rag"]["index_updated"] is True

    svc2.store.upsert_documents(
        [
            CorporateDocumentRecord(
                document_id="doc_fc_b",
                entity_id="hdfc",
                company_id="hdfc_bank",
                provider="nse_corporate",
                document_type="investor_presentation",
                file_format="html",
                title="HDFC Presentation B",
                source_url="https://example.com/b.html",
                local_path=str(b_html),
                lifecycle_status="discovered",
            )
        ]
    )

    real_load = corp_docs_mod.load_index

    def _fail_load(*args, **kwargs):
        raise OSError("Simulated unreadable index")

    monkeypatch.setattr(corp_docs_mod, "load_index", _fail_load)
    res_b_blocked = proc2.process_documents(download_missing=False, process_earnings=False)
    assert res_b_blocked["rag"]["index_updated"] is False
    assert "error" in res_b_blocked["rag"]
    mid_docs = {d.document_id: d for d in svc2.store.query_documents(entity_id="hdfc")}
    assert mid_docs["doc_fc_a"].lifecycle_status == "indexed"
    assert mid_docs["doc_fc_b"].lifecycle_status == "chunked"

    # Once readable again, A must STILL exist on disk and next run recovers B into the merged index
    monkeypatch.setattr(corp_docs_mod, "load_index", real_load)
    assert [
        c["source_id"]
        for c in search_corporate_and_base_rag(
            "UniqueAlphaToken901",
            entity_key="hdfc",
            corporate_index_dir=proc2.index_dir,
            base_index_dir=tmp_path / "no_base",
        )["citations"]
    ] == ["doc_fc_a"]

    res_recover = proc2.process_documents(download_missing=False, process_earnings=False)
    assert res_recover["rag"]["index_updated"] is True
    end_docs = {d.document_id: d for d in svc2.store.query_documents(entity_id="hdfc")}
    assert end_docs["doc_fc_a"].lifecycle_status == "indexed"
    assert end_docs["doc_fc_b"].lifecycle_status == "indexed"
    assert [
        c["source_id"]
        for c in search_corporate_and_base_rag(
            "UniqueAlphaToken901",
            entity_key="hdfc",
            corporate_index_dir=proc2.index_dir,
            base_index_dir=tmp_path / "no_base",
        )["citations"]
    ] == ["doc_fc_a"]
    assert [
        c["source_id"]
        for c in search_corporate_and_base_rag(
            "UniqueBetaToken902",
            entity_key="hdfc",
            corporate_index_dir=proc2.index_dir,
            base_index_dir=tmp_path / "no_base",
        )["citations"]
    ] == ["doc_fc_b"]

    # 3. Removing ONLY manifest.json while chunks.jsonl / indexed DB rows exist must ALSO fail closed and preserve chunks.jsonl
    c_html = tmp_path / "filing_c.html"
    c_html.write_text("<html><body><p>Third Batch Filing UniqueGammaToken903.</p></body></html>", encoding="utf-8")
    svc2.store.upsert_documents(
        [
            CorporateDocumentRecord(
                document_id="doc_fc_c",
                entity_id="hdfc",
                company_id="hdfc_bank",
                provider="nse_corporate",
                document_type="investor_presentation",
                file_format="html",
                title="HDFC Presentation C",
                source_url="https://example.com/c.html",
                local_path=str(c_html),
                lifecycle_status="discovered",
            )
        ]
    )
    (proc2.index_dir / "manifest.json").unlink()
    res_missing_manifest = proc2.process_documents(download_missing=False, process_earnings=False)
    assert res_missing_manifest["rag"]["index_updated"] is False
    assert "error" in res_missing_manifest["rag"]
    after_missing = {d.document_id: d for d in svc2.store.query_documents(entity_id="hdfc")}
    assert after_missing["doc_fc_a"].lifecycle_status == "indexed"
    assert after_missing["doc_fc_b"].lifecycle_status == "indexed"
    assert after_missing["doc_fc_c"].lifecycle_status == "chunked"
    chunks_text = (proc2.index_dir / "chunks.jsonl").read_text(encoding="utf-8")
    assert "UniqueAlphaToken901" in chunks_text and "UniqueBetaToken902" in chunks_text
    assert "UniqueGammaToken903" not in chunks_text




