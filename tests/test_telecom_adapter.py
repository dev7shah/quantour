"""Unit and integration tests for the Telecom industry adapter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantour.core.database import QuantourDatabase
from quantour.core.models import DownloadRecord, StagedPage
from quantour.core.validation import validate_observations
from quantour.industries.registry import get_adapter
from quantour.industries.telecom.extractor import TelecomAdapter, _extract_trai_pr140, _extract_trai_qpir


def test_registry_loads_telecom_and_rejects_unimplemented_industries() -> None:
    adapter = get_adapter("telecom")
    assert adapter.industry_id == "telecom"
    assert len(adapter.get_companies()) == 3
    assert len(adapter.get_periods()) == 6
    assert "rural_wireless_mix" in {m.metric_id for m in adapter.get_metrics()}

    assert get_adapter("banking").industry_id == "banking"

    with pytest.raises(ValueError, match="Unsupported industry"):
        get_adapter("it_services")


def test_telecom_sources_manifest_has_no_placeholder_urls() -> None:
    adapter = TelecomAdapter()
    sources = adapter.get_sources()
    assert {s.source_id for s in sources} >= {"trai_qpir_2026_q3", "vi_bse_transcript_2026_q2"}
    for src in sources:
        if src.expected_status == "not_published":
            assert src.document_url is None
        else:
            assert src.document_url and src.document_url.startswith("https://")
            assert "example.com" not in src.document_url


def test_telecom_adapter_extracts_staged_pages_and_manual_csv(tmp_path: Path) -> None:
    staging_dir = tmp_path / "staging" / "telecom"
    staging_dir.mkdir(parents=True)

    # Minimal staged JSON mimicking RIL Media Release for Jio Platforms (2025-Q2).
    ril_pages = {
        "source_id": "ril_media_release_2025_q2",
        "pages": [
            {
                "source_id": "ril_media_release_2025_q2",
                "page_number": 4,
                "text": (
                    "CONSOLIDATED JIO PLATFORMS LIMITED\n"
                    "Gross Revenue\n41,054\n39,853\n"
                    "Revenue from Operations\n35,032\n33,986\n"
                    "EBITDA\n18,135\n17,016\n"
                    "EBITDA Margin (%)*\n51.8\n50.1\n"
                ),
                "tables": [],
                "char_count": 120,
                "table_count": 0,
            },
            {
                "source_id": "ril_media_release_2025_q2",
                "page_number": 5,
                "text": (
                    "B. OPERATIONAL UPDATE\n"
                    "Jio subscribers\n"
                    "Customer Base\nMillion\n498.1\n488.2\n"
                    "ARPU\n₹\n208.8\n206.2\n"
                ),
                "tables": [],
                "char_count": 90,
                "table_count": 0,
            },
        ],
    }
    (staging_dir / "ril_media_release_2025_q2.json").write_text(
        json.dumps(ril_pages), encoding="utf-8"
    )

    manual_csv = tmp_path / "manual.csv"
    manual_csv.write_text(
        "company_id,period_id,metric_id,source_id,source_page_number,raw_value,raw_unit,"
        "reporting_scope,scope_group,accounting_standard,evidence_snippet,confidence_score,"
        "review_status,review_reason\n"
        'vi,2025-Q2,capex,vi_qr_2025_q2,13,"Rs. 24.4 billion",INR_BILLION,consolidated_india,'
        'india_operator_reported,Ind AS 116,"Capex stood at Rs. 24.4 billion.",0.98,verified,Manual check\n',
        encoding="utf-8",
    )

    adapter = TelecomAdapter(manual_csv_path=manual_csv)
    sources = [s for s in adapter.get_sources() if s.source_id == "ril_media_release_2025_q2"]
    dl_records = {
        "ril_media_release_2025_q2": DownloadRecord(
            source_id="ril_media_release_2025_q2",
            download_status="cached",
            http_status=200,
            page_count=2,
        )
    }

    obs = adapter.extract_observations(sources, dl_records, staging_dir)
    issues = validate_observations(obs, adapter.get_metrics())
    assert [i for i in issues if i.severity == "ERROR"] == []

    by_key = {(o.company_id, o.period_id, o.metric_id, o.reporting_scope): o for o in obs}
    assert by_key[("jio", "2025-Q2", "revenue", "digital_services_jpl")].canonical_value == 35032.0
    assert by_key[("jio", "2025-Q2", "arpu", "digital_services_jpl")].canonical_value == 208.8
    assert by_key[("vi", "2025-Q2", "capex", "consolidated_india")].canonical_value == 2440.0
    assert by_key[("jio", "2025-Q2", "capex", "digital_services_jpl")].canonical_value is None

    # Verify full end-to-end persistence in DuckDB on tmp_path.
    with QuantourDatabase(tmp_path / "quantour.duckdb") as db:
        db.initialize_schema()
        db.upsert_industries([adapter.get_industry()])
        db.upsert_companies(adapter.get_companies())
        db.upsert_periods(adapter.get_periods())
        db.upsert_metrics(adapter.get_metrics())
        db.upsert_sources(adapter.get_sources())
        db.replace_industry_observations("telecom", obs)
        db.replace_validation_issues(issues)
        count = db.query_df("SELECT COUNT(*) AS n FROM observations").iloc[0]["n"]
        assert int(count) == len(obs)


@pytest.mark.parametrize(
    ("mobile_vi", "ubr", "national", "vi_count", "jio_count"),
    [
        ("0", "200000", "10", 0.0, 2.3),
        ("—", "200000", "10", None, 2.3),
        ("0", None, "10", 0.0, None),
        ("0", "200000", None, 0.0, 2.3),
        ("0", "200000", "0", 0.0, 2.3),
    ],
)
def test_trai_share_requires_complete_operator_and_market_totals(
    mobile_vi, ubr, national, vi_count, jio_count
):
    adapter = TelecomAdapter()
    source = next(s for s in adapter.get_sources() if s.source_id == "trai_sub_pr_2026_q3")
    pages = {
        20: "\n".join(["Total", "0", "1000000", "0", "0", "0", mobile_vi,
                       "0", "0", "0", "0", "0", "2000000", "0", "3000000", "0"]),
        24: "TOTAL\n0\n0\n0\n100000\n0\n100000",
        6: "Urban subscriptions increased to 5 million at the end of September 2026.",
    }
    if ubr is not None:
        pages[25] = f"TOTAL\n0\n{ubr}"
    if national is not None:
        pages[6] += (
            " Wireless (mobile + Fixed Wireless Access) subscribers increased from 9 million "
            f"at the end of August 2026 to {national} million at the end of September 2026."
        )

    observations = _extract_trai_pr140(
        source, [StagedPage(source.source_id, n, text) for n, text in pages.items()],
        {m.metric_id: m.canonical_unit for m in adapter.get_metrics()},
    )
    values = {(o.company_id, o.metric_id): o for o in observations}
    assert len(values) == 6
    for company, count in {"airtel": 1.0, "vi": vi_count, "jio": jio_count}.items():
        share = None if count is None or national in (None, "0") else round(100 * count / float(national), 2)
        for metric, expected in [("subscribers", count), ("market_share", share)]:
            obs = values[company, metric]
            assert obs.canonical_value == expected
            assert obs.review_status == ("missing" if expected is None else "needs_review")
    assert not [i for i in validate_observations(observations, adapter.get_metrics()) if i.severity == "ERROR"]


def test_trai_qpir_keeps_national_mobile_and_rural_perimeters_distinct():
    adapter = TelecomAdapter()
    source = next(s for s in adapter.get_sources() if s.source_id == "trai_qpir_2026_q3")
    pages = [
        StagedPage(source.source_id, 34, "Table 1.11: Growth in Wireless Subscriber base\n"
                   "Reliance Jio\nInfocom Ltd.\n517.63\n526.25\n8.61\n1.66%\n39.81%\n39.89%\n"
                   "Vodafone\nIdea Ltd.\n198.82\n200.12\n1.30\n0.65%\n15.29%\n15.17%"),
        StagedPage(source.source_id, 40, "Table 1.17: Rural Wireless Subscriber Base and Market Share\n"
                   "Reliance Jio\n526.25\n229.52\n43.61%\n41.37%"),
        StagedPage(source.source_id, 42, "Table 1.19: Growth in Wireless (Mobile) Subscriber Base\n"
                   "Reliance Jio\n503.58\n511.14\n7.56\n1.50%\n39.27%\n39.32%"),
    ]
    rows = _extract_trai_qpir(source, pages, {m.metric_id: m.canonical_unit for m in adapter.get_metrics()})
    found = {(o.company_id, o.reporting_scope, o.metric_id): (o.canonical_value, o.source_page_number) for o in rows}
    assert found["jio", "trai_wireless_total", "subscribers"] == (526.25, 34)
    assert found["vi", "trai_wireless_total", "market_share"] == (15.17, 34)
    assert found["jio", "trai_rural_wireless", "market_share"] == (41.37, 40)
    assert found["jio", "trai_rural_wireless", "rural_wireless_mix"] == (43.61, 40)
    assert found["jio", "trai_mobile_only", "subscribers"] == (511.14, 42)


def test_june_2025_rjil_observations_have_one_source_per_metric(tmp_path):
    root = Path(__file__).resolve().parents[1]
    adapter = TelecomAdapter(manual_csv_path=root / "data/staging/telecom_manual_verified.csv")
    observations = adapter.extract_observations([], {}, tmp_path)
    june = [o for o in observations if o.reporting_scope == "rjil_standalone" and o.period_id == "2025-Q2"]
    assert len(june) == 3
    assert {o.metric_id: o.canonical_value for o in june} == {
        "revenue": 30882, "ebitda": 17301, "ebitda_margin": 56.0,
    }
    assert all((o.source_id, o.source_page_number, o.review_status) ==
               ("jio_analyst_pres_2025_q2", 22, "verified") for o in june)


def test_repeated_manual_rows_reach_the_ingestion_audit(tmp_path, monkeypatch) -> None:
    from quantour import cli

    manual = tmp_path / "manual.csv"
    header, row, *_ = Path(TelecomAdapter().manual_csv_path).read_text().splitlines()
    manual.write_text("\n".join([header, row, row]) + "\n")
    monkeypatch.setattr(cli, "get_adapter", lambda industry: TelecomAdapter(manual_csv_path=manual))
    data_dir = tmp_path / "data"
    assert cli.run_ingestion("telecom", data_dir=data_dir, docs_dir=tmp_path, offline=True) == 1

    with QuantourDatabase(data_dir / "processed/quantour.duckdb") as db:
        issue, = db.conn.execute(
            "SELECT entity_ref, details_json FROM validation_issues WHERE rule_id = 'VAL_DUPLICATE_ID'"
        ).fetchall()
        observation_id, details = issue
        assert len(json.loads(details)["occurrences"]) == 2
        assert db.conn.execute(
            "SELECT validation_status FROM observations WHERE observation_id = ?", [observation_id]
        ).fetchall() == [("quarantined",)]
    assert "Observation IDs repeated during extraction:** `1`" in (tmp_path / "data_quality_report.md").read_text()
