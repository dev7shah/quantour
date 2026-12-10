"""Tests for Quantour Phase 3 deterministic insights engine & read-only CLI subcommands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantour import cli
from quantour.core.database import QuantourDatabase
from quantour.intelligence import generate_telecom_insights

REPO_DB = Path(__file__).resolve().parents[1] / "data" / "processed" / "quantour.duckdb"


def test_generate_telecom_insights_returns_verified_non_causal_insights() -> None:
    insights = generate_telecom_insights(db_path=REPO_DB)
    # Must generate at least 5 real validated insights
    assert len(insights) >= 5

    rule_ids = {ins.rule_id for ins in insights}
    assert "RULE_REVENUE_GROWTH_DESPITE_SUBSCRIBER_DECLINE" in rule_ids
    assert "RULE_ARPU_GROWTH_EXCEEDS_SUBSCRIBER_GROWTH" in rule_ids
    assert "RULE_MARGIN_COMPRESSION_DESPITE_REV_GROWTH" in rule_ids
    assert "RULE_PEER_OUTPERFORMANCE" in rule_ids
    assert "RULE_MARKET_CONCENTRATION_AND_SHARE_SHIFT" in rule_ids

    for ins in insights:
        assert ins.headline
        assert ins.business_observation
        assert ins.period_range
        assert ins.calculation_methodology
        assert ins.formula
        assert ins.supporting_metrics
        assert ins.limitations
        assert "causal" in ins.non_causal_note.lower()
        assert len(ins.sources) >= 1
        assert all(s.source_id and s.document_url and s.page_number and s.page_number >= 1 for s in ins.sources)
        # Clean JSON serialization check
        dumped = json.dumps(ins.to_dict())
        assert ins.rule_id in dumped

    # Margin compression insight for Vi 2026-Q3 QoQ must cite vi_bse_qr_2026_q3 specifically
    vi_margin = [ins for ins in insights if ins.rule_id == "RULE_MARGIN_COMPRESSION_DESPITE_REV_GROWTH"]
    assert len(vi_margin) == 1
    assert {s.source_id for s in vi_margin[0].sources} == {"vi_bse_qr_2026_q3"}


def test_generate_telecom_insights_blocks_writable_db_handle() -> None:
    with QuantourDatabase(REPO_DB, read_only=False) as rw_db:
        with pytest.raises(PermissionError, match="read_only=True"):
            generate_telecom_insights(db=rw_db)


def test_cli_analyze_and_insights_execute_readonly(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["analyze", "--industry", "telecom", "--format", "json"]) == 0
    analyze_out = json.loads(capsys.readouterr().out)
    assert analyze_out["period"] == "2026-Q3"
    assert len(analyze_out["revenue_rankings"]) == 3
    default_hhi, = analyze_out["hhi_concentration"]
    assert default_hhi["period"] == "2026-Q3"
    assert default_hhi["status"] == "ok"
    assert default_hhi["hhi_lower_bound"] == pytest.approx(3248.67, abs=1e-2)

    assert cli.main(["analyze", "--period", "2026-Q2", "--format", "json"]) == 0
    june_hhi, = json.loads(capsys.readouterr().out)["hhi_concentration"]
    assert june_hhi["period"] == "2026-Q2"
    assert june_hhi["status"] == "ok"
    assert june_hhi["hhi_lower_bound"] == pytest.approx(3242.17)

    assert cli.main(["insights", "--industry", "telecom", "--format", "json"]) == 0
    insights_out = json.loads(capsys.readouterr().out)
    assert len(insights_out) >= 5
    assert all(item["sources"] and item["limitations"] for item in insights_out)


@pytest.mark.parametrize(("scope_group", "expected"), [
    ("india_operator_reported", {
        ("airtel", "india_mobile"): "ok",
        ("jio", "rjil_standalone"): "insufficient_data",
        ("vi", "consolidated_india"): "ok",
    }),
    ("airtel_consolidated_group", {("airtel", "consolidated_group"): "blocked"}),
    ("jpl_digital_consolidated", {("jio", "digital_services_jpl"): "ok"}),
    ("pre_indas116_cash", {}),
])
def test_cli_decomposition_respects_scope_group(
    scope_group: str, expected: dict[tuple[str, str], str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["analyze", "--scope-group", scope_group, "--format", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)["revenue_decomposition"]
    assert all(row["scope_group"] == scope_group for row in rows)
    assert {(r["company_id"], r["reporting_scope"]): r["status"] for r in rows} == expected
