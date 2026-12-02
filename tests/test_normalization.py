"""Unit tests for unit normalization, parsing, transformation metadata, and reconciliation."""

from __future__ import annotations

import pytest

from quantour.core.normalization import (
    build_observation_id,
    canonicalize_identifier,
    check_scope_comparability,
    classify_value_state,
    deduplicate_and_reconcile,
    normalize_value,
    normalize_value_with_metadata,
    parse_numeric_string,
)
from quantour.industries.telecom.metrics import get_telecom_aliases


def test_parse_numeric_string_handles_indian_formats_zero_and_nulls() -> None:
    assert parse_numeric_string("₹ 49,463 Cr") == 49463.0
    assert parse_numeric_string("110.2 bn") == 110.2
    assert parse_numeric_string("41.9%") == 41.9
    assert parse_numeric_string("(125.5)") == -125.5
    assert parse_numeric_string("0") == 0.0
    assert parse_numeric_string("0.0%") == 0.0
    assert parse_numeric_string("—") is None
    assert parse_numeric_string("N/A") is None
    assert parse_numeric_string(None) is None


def test_classify_value_state_distinguishes_zero_unknown_and_not_applicable() -> None:
    assert classify_value_state("0") == (0.0, "zero")
    assert classify_value_state("—") == (None, "unknown_not_disclosed")
    assert classify_value_state(None, is_applicable=True) == (None, "unknown_not_disclosed")
    assert classify_value_state(None, is_applicable=False) == (None, "not_applicable")
    assert classify_value_state("Not Applicable") == (None, "not_applicable")
    assert classify_value_state("250") == (250.0, None)


def test_normalize_value_unit_conversions_metadata_and_null_preservation() -> None:
    assert normalize_value(None, "INR_MILLION", "INR_CRORE") is None
    val, factor, note = normalize_value_with_metadata(110225.0, "INR_MILLION", "INR_CRORE")
    assert val == 11022.5
    assert factor == 0.1
    assert "INR_MILLION -> INR_CRORE" in note

    assert normalize_value(110.2, "INR_BILLION", "INR_CRORE") == 11020.0
    assert normalize_value(498.5, "MILLION_SUBSCRIBERS", "MILLION_SUBSCRIBERS") == 498.5
    assert normalize_value(4985.0, "LAKH_SUBSCRIBERS", "MILLION_SUBSCRIBERS") == 498.5
    assert normalize_value(0.419, "RATIO", "PERCENT") == 41.9


def test_normalize_value_rejects_incompatible_units() -> None:
    with pytest.raises(ValueError, match="Incompatible or unsupported unit conversion"):
        normalize_value(41.9, "PERCENT", "INR_CRORE")


def test_canonicalize_identifier_uses_adapter_aliases() -> None:
    aliases = get_telecom_aliases()
    assert canonicalize_identifier("Vodafone Idea Ltd.", aliases["companies"], kind="company") == "vi"
    assert canonicalize_identifier("Bharti Airtel Limited", aliases["companies"], kind="company") == "airtel"
    assert canonicalize_identifier("Q1 FY26", aliases["periods"], kind="period") == "2025-Q2"
    assert canonicalize_identifier("Customer ARPU (Excluding M2M)", aliases["metrics"], kind="metric") == "arpu"

    with pytest.raises(ValueError, match="Unrecognized company"):
        canonicalize_identifier("Unknown Telco", aliases["companies"], kind="company")


def test_check_scope_comparability_flags_mixed_scopes() -> None:
    ok, groups = check_scope_comparability(["india_operator_reported", "india_operator_reported"])
    assert ok is True
    assert groups == ["india_operator_reported"]

    mixed_ok, mixed_groups = check_scope_comparability(
        ["india_operator_reported", "airtel_consolidated_group"]
    )
    assert mixed_ok is False
    assert mixed_groups == ["airtel_consolidated_group", "india_operator_reported"]


def test_build_observation_id_is_deterministic() -> None:
    id1 = build_observation_id("jio", "2025-Q2", "revenue", "digital_services_jpl", "src1")
    id2 = build_observation_id("jio", "2025-Q2", "revenue", "digital_services_jpl", "src1")
    id3 = build_observation_id("jio", "2025-Q2", "revenue", "rjil_standalone", "src1")
    assert id1 == id2
    assert id1 != id3


def test_deduplicate_and_reconcile_resolves_ranked_conflict_and_quarantines_unranked(obs_factory) -> None:
    orig = obs_factory(
        observation_id="vi_q3_old",
        company_id="vi",
        period_id="2025-Q4",
        metric_id="ebitda",
        reporting_scope="consolidated_india",
        source_id="vi_qr_2025_q4",
        canonical_value=4816.0,
    )
    restated = obs_factory(
        observation_id="vi_q3_new",
        company_id="vi",
        period_id="2025-Q4",
        metric_id="ebitda",
        reporting_scope="consolidated_india",
        source_id="vi_bse_qr_2026_q3",
        canonical_value=4818.0,
    )

    # Ranked resolution keeps restated and quarantines superseded filing.
    kept, quarantined, issues = deduplicate_and_reconcile(
        [orig, restated],
        source_rank_fn=lambda o: (2 if o.source_id == "vi_bse_qr_2026_q3" else 1, o.source_id),
    )
    assert len(kept) == 1
    assert kept[0].canonical_value == 4818.0
    assert len(quarantined) == 1
    assert quarantined[0].observation_id == "vi_q3_old"
    assert quarantined[0].validation_status == "quarantined"
    assert any(i.rule_id == "VAL_CONFLICTING_SOURCES" and i.severity == "WARNING" for i in issues)

    # Unranked tie quarantines both as unresolved ERROR.
    kept_tie, quar_tie, tie_issues = deduplicate_and_reconcile([orig, restated])
    assert kept_tie == []
    assert len(quar_tie) == 2
    assert any(i.rule_id == "VAL_CONFLICTING_SOURCES" and i.severity == "ERROR" for i in tie_issues)


@pytest.mark.parametrize("source_order", [("filing-a", "filing-b"), ("filing-b", "filing-a")])
def test_same_priority_conflict_has_no_authoritative_winner(obs_factory, source_order) -> None:
    from quantour.industries.telecom.extractor import TelecomAdapter

    rows = [
        obs_factory(observation_id=source, source_id=source, canonical_value=value)
        for source, value in zip(source_order, [100, 101])
    ]
    kept, quarantined, issues = deduplicate_and_reconcile(rows, source_rank_fn=TelecomAdapter().source_rank)
    assert kept == []
    assert {row.source_id for row in quarantined} == set(source_order)
    assert [(issue.rule_id, issue.severity) for issue in issues] == [("VAL_CONFLICTING_SOURCES", "ERROR")]
