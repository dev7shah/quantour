"""Unit tests for Phase 2 validation, FK/schema checks, and quarantine partitioning."""

from __future__ import annotations

import pytest

from quantour.core.validation import (
    assert_comparable_selection,
    partition_observations,
    validate_observations,
)


def test_validation_passes_clean_observation(
    sample_metrics, sample_company, sample_period, sample_source, obs_factory
) -> None:
    obs = obs_factory()
    issues = validate_observations(
        [obs],
        sample_metrics,
        companies=[sample_company],
        periods=[sample_period],
        sources=[sample_source],
        valid_scope_groups={"india_operator_reported": ["india_mobile"]},
    )
    assert [i for i in issues if i.severity in {"ERROR", "WARNING"}] == []
    valid, quarantined, missing = partition_observations([obs], issues)
    assert len(valid) == 1 and valid[0].validation_status == "valid"
    assert quarantined == [] and missing == []


def test_validation_detects_schema_fk_nonfinite_and_invalid_scope(
    sample_metrics, sample_company, sample_period, sample_source, obs_factory
) -> None:
    bad_fk = obs_factory(
        observation_id="bad_fk",
        company_id="unknown_co",
        period_id="1999-Q1",
        source_id="missing_src",
    )
    bad_nan = obs_factory(observation_id="bad_nan", canonical_value=float("nan"))
    bad_scope = obs_factory(
        observation_id="bad_scope",
        reporting_scope="consolidated_group",
        scope_group="india_operator_reported",
    )
    issues = validate_observations(
        [bad_fk, bad_nan, bad_scope],
        sample_metrics,
        companies=[sample_company],
        periods=[sample_period],
        sources=[sample_source],
        valid_scope_groups={"india_operator_reported": ["india_mobile"]},
    )
    rules = {i.rule_id for i in issues}
    assert {"VAL_UNKNOWN_COMPANY_FK", "VAL_UNKNOWN_PERIOD_FK", "VAL_UNKNOWN_SOURCE_FK"} <= rules
    assert "VAL_NON_FINITE_NUMERIC" in rules
    assert "VAL_INVALID_SCOPE_COMBINATION" in rules


def test_validation_detects_duplicates_and_conflicts(sample_metrics, obs_factory) -> None:
    o1 = obs_factory(observation_id="dup_1", canonical_value=27397.0, source_id="s1")
    o2 = obs_factory(observation_id="dup_1", canonical_value=27397.0, source_id="s1")
    o3 = obs_factory(observation_id="other_2", canonical_value=28000.0, source_id="s2")
    issues = validate_observations([o1, o2, o3], sample_metrics)
    rule_ids = {i.rule_id for i in issues}
    assert "VAL_DUPLICATE_ID" in rule_ids
    assert "VAL_CONFLICTING_SOURCES" in rule_ids


def test_validation_enforces_provenance_and_null_rules(sample_metrics, obs_factory) -> None:
    missing_page = obs_factory(observation_id="bad_page", source_page_number=None)
    bad_null = obs_factory(
        observation_id="bad_null",
        canonical_value=None,
        raw_value=None,
        review_status="verified",
    )
    good_null = obs_factory(
        observation_id="good_null",
        canonical_value=None,
        raw_value=None,
        source_page_number=None,
        evidence_snippet=None,
        review_status="missing",
        null_reason_type="unknown_not_disclosed",
        review_reason="Capex not broken out separately in quarterly release.",
    )
    issues = validate_observations([missing_page, bad_null, good_null], sample_metrics)
    by_entity = {(i.entity_ref, i.rule_id): i for i in issues}
    assert ("bad_page", "VAL_MISSING_PAGE_PROVENANCE") in by_entity
    assert ("bad_null", "VAL_NULL_STATUS_MISMATCH") in by_entity
    assert by_entity[("good_null", "VAL_MISSING_DISCLOSURE")].severity == "INFO"


def test_validation_checks_unit_consistency_bounds_and_quarantines_review_flags(
    sample_metrics, obs_factory
) -> None:
    clean_ok = obs_factory(observation_id="ok_1")
    wrong_unit = obs_factory(observation_id="u1", canonical_unit="INR_BILLION")
    out_of_bounds = obs_factory(
        observation_id="b1",
        metric_id="ebitda_margin",
        canonical_value=145.0,
        canonical_unit="PERCENT",
        raw_unit="PERCENT",
    )
    low_conf = obs_factory(
        observation_id="r1",
        confidence_score=0.65,
        review_status="needs_review",
        review_reason="Ambiguous table header",
    )
    obs_list = [clean_ok, wrong_unit, out_of_bounds, low_conf]
    issues = validate_observations(obs_list, sample_metrics)
    rule_ids = {i.rule_id for i in issues}
    assert "VAL_INCONSISTENT_UNIT" in rule_ids
    assert "VAL_ABOVE_EXPECTED_MAX" in rule_ids
    assert "VAL_NEEDS_MANUAL_REVIEW" in rule_ids

    valid, quarantined, missing = partition_observations(obs_list, issues)
    assert [o.observation_id for o in valid] == ["ok_1"]
    assert {o.observation_id for o in quarantined} == {"u1", "b1", "r1"}
    assert missing == []


def test_assert_comparable_selection_blocks_mixed_scope_groups(obs_factory) -> None:
    o_india = obs_factory(scope_group="india_operator_reported")
    o_global = obs_factory(
        observation_id="airtel_cons",
        reporting_scope="consolidated_group",
        scope_group="airtel_consolidated_group",
    )
    with pytest.raises(ValueError, match="Incompatible reporting scopes"):
        assert_comparable_selection([o_india, o_global])
