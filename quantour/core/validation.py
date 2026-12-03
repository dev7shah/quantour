"""Data quality, schema/FK integrity, provenance, and scope-comparability validation.

Why validation sits inside `core/`:
Every industry adapter produces `ObservationRecord` objects. Running a single
industry-agnostic audit suite guarantees that schema gaps, FK mismatches,
out-of-range numbers, incompatible scopes, duplicates, cross-document conflicts,
and incomplete provenance are detected uniformly across industries—and lets
downstream consumers cleanly separate `valid` observations from `quarantined`
or `missing` records without ever deleting anomalies or fabricating replacements.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import math
from typing import Iterable, Mapping, Sequence

from quantour.core.models import (
    CompanySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
    ValidationIssue,
)
from quantour.core.normalization import UNIT_CONVERSION_FACTORS, check_scope_comparability

REQUIRED_OBSERVATION_FIELDS = (
    "observation_id",
    "industry_id",
    "company_id",
    "period_id",
    "metric_id",
    "source_id",
    "canonical_unit",
    "reporting_scope",
    "scope_group",
    "extraction_method",
    "review_status",
)


def validate_observations(
    observations: Sequence[ObservationRecord],
    metrics: Sequence[MetricSpec],
    *,
    companies: Sequence[CompanySpec] | None = None,
    periods: Sequence[PeriodSpec] | None = None,
    sources: Sequence[SourceSpec] | None = None,
    valid_scope_groups: Mapping[str, Sequence[str]] | None = None,
    confidence_review_threshold: float = 0.85,
) -> list[ValidationIssue]:
    """Run all core data quality checks and return structured `ValidationIssue`s."""
    issues: list[ValidationIssue] = []
    metric_map = {m.metric_id: m for m in metrics}
    company_ids = {c.company_id for c in companies} if companies is not None else None
    period_map = {p.period_id: p for p in periods} if periods is not None else None
    source_map = {s.source_id: s for s in sources} if sources is not None else None

    issues.extend(
        _check_schema_and_foreign_keys(
            observations, company_ids=company_ids, period_map=period_map, source_map=source_map
        )
    )
    issues.extend(_check_duplicates(observations))
    issues.extend(_check_missing_and_provenance(observations, source_map=source_map))
    issues.extend(_check_units_types_and_bounds(observations, metric_map))
    issues.extend(_check_scope_consistency(observations, valid_scope_groups=valid_scope_groups))
    issues.extend(_check_manual_review_flags(observations, confidence_review_threshold))
    return issues


def _check_schema_and_foreign_keys(
    observations: Sequence[ObservationRecord],
    *,
    company_ids: set[str] | None,
    period_map: dict[str, PeriodSpec] | None,
    source_map: dict[str, SourceSpec] | None,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    if period_map is not None:
        for pid, period in period_map.items():
            if period.period_start_date > period.period_end_date or period.duration_days <= 0:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_INVALID_PERIOD_DEFINITION",
                        severity="ERROR",
                        category="schema",
                        entity_ref=pid,
                        message=f"Reporting period {pid} has invalid start/end dates.",
                    )
                )

    for obs in observations:
        missing_req = [
            f for f in REQUIRED_OBSERVATION_FIELDS if not getattr(obs, f, None)
        ]
        if missing_req:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MISSING_REQUIRED_FIELD",
                    severity="ERROR",
                    category="schema",
                    entity_ref=obs.observation_id or "<unknown>",
                    message=f"Missing required observation field(s): {missing_req}",
                    details={"missing_fields": missing_req},
                )
            )

        if company_ids is not None and obs.company_id not in company_ids:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_UNKNOWN_COMPANY_FK",
                    severity="ERROR",
                    category="foreign_key",
                    entity_ref=obs.observation_id,
                    message=f"company_id '{obs.company_id}' does not exist in companies table.",
                )
            )
        if period_map is not None and obs.period_id not in period_map:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_UNKNOWN_PERIOD_FK",
                    severity="ERROR",
                    category="foreign_key",
                    entity_ref=obs.observation_id,
                    message=f"period_id '{obs.period_id}' does not exist in reporting_periods table.",
                )
            )
        if source_map is not None and obs.source_id not in source_map:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_UNKNOWN_SOURCE_FK",
                    severity="ERROR",
                    category="foreign_key",
                    entity_ref=obs.observation_id,
                    message=f"source_id '{obs.source_id}' does not exist in sources manifest.",
                )
            )
    return issues


def _check_duplicates(observations: Sequence[ObservationRecord]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    seen_ids: dict[str, int] = defaultdict(int)
    multi_source: dict[tuple[str, str, str, str], list[ObservationRecord]] = defaultdict(list)

    for obs in observations:
        seen_ids[obs.observation_id] += 1
        multi_source[(obs.company_id, obs.period_id, obs.metric_id, obs.reporting_scope)].append(obs)

    for obs_id, count in seen_ids.items():
        if count > 1:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_DUPLICATE_ID",
                    severity="ERROR",
                    category="duplicate",
                    entity_ref=obs_id,
                    message=f"Duplicate observation_id appeared {count} times.",
                    details={"count": count},
                )
            )

    for key, group in multi_source.items():
        non_null_vals = {
            obs.canonical_value for obs in group if obs.canonical_value is not None
        }
        if len(group) > 1 and len(non_null_vals) > 1:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_CONFLICTING_SOURCES",
                    severity="WARNING",
                    category="duplicate",
                    entity_ref="|".join(key),
                    message=(
                        f"Multiple sources yielded differing values for the same scope: "
                        f"{sorted(non_null_vals)}"
                    ),
                    details={
                        "observation_ids": [o.observation_id for o in group],
                        "source_ids": [o.source_id for o in group],
                    },
                )
            )
    return issues


STRUCTURED_EXTRACTION_PREFIXES: tuple[str, ...] = (
    "automated_edgar",
    "automated_nse_xbrl",
    "automated_yfinance",
    "automated_rbi",
)


def _is_structured_extraction(extraction_method: str | None) -> bool:
    method = (extraction_method or "").strip().lower()
    return method.startswith(STRUCTURED_EXTRACTION_PREFIXES)


def _check_missing_and_provenance(
    observations: Sequence[ObservationRecord],
    *,
    source_map: dict[str, SourceSpec] | None,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    for obs in observations:
        if obs.canonical_value is None:
            if obs.review_status != "missing":
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_NULL_STATUS_MISMATCH",
                        severity="ERROR",
                        category="missing",
                        entity_ref=obs.observation_id,
                        message="Null canonical_value must have review_status='missing'.",
                        details={"review_status": obs.review_status},
                    )
                )
            elif obs.null_reason_type not in (None, "unknown_not_disclosed", "not_applicable"):
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_INVALID_NULL_REASON",
                        severity="ERROR",
                        category="missing",
                        entity_ref=obs.observation_id,
                        message=f"Unexpected null_reason_type={obs.null_reason_type!r} for NULL value.",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_MISSING_DISCLOSURE",
                        severity="INFO",
                        category="missing",
                        entity_ref=obs.observation_id,
                        message=obs.review_reason or "Missing disclosure preserved as NULL.",
                        details={
                            "company_id": obs.company_id,
                            "period_id": obs.period_id,
                            "metric_id": obs.metric_id,
                            "reporting_scope": obs.reporting_scope,
                            "null_reason_type": obs.null_reason_type or "unknown_not_disclosed",
                        },
                    )
                )
            continue

        is_structured = _is_structured_extraction(obs.extraction_method)
        if not obs.source_id:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MISSING_PAGE_PROVENANCE",
                    severity="ERROR",
                    category="provenance",
                    entity_ref=obs.observation_id,
                    message="Non-null observation lacks source_id.",
                    details={"source_id": obs.source_id, "page": obs.source_page_number},
                )
            )
        elif not is_structured and (obs.source_page_number is None or obs.source_page_number < 1):
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MISSING_PAGE_PROVENANCE",
                    severity="ERROR",
                    category="provenance",
                    entity_ref=obs.observation_id,
                    message="Non-null observation lacks source_id or valid 1-indexed page number.",
                    details={"source_id": obs.source_id, "page": obs.source_page_number},
                )
            )
        if not obs.evidence_snippet or not obs.raw_value:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MISSING_EVIDENCE_SNIPPET",
                    severity="ERROR",
                    category="provenance",
                    entity_ref=obs.observation_id,
                    message="Non-null observation lacks verbatim raw_value or evidence_snippet.",
                )
            )
        if source_map is not None and obs.source_id in source_map:
            src = source_map[obs.source_id]
            if src.expected_status == "available" and (
                not src.document_url or not src.document_url.startswith("https://")
            ):
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_MISSING_SOURCE_URL",
                        severity="ERROR",
                        category="provenance",
                        entity_ref=obs.observation_id,
                        message=f"Source '{obs.source_id}' lacks a valid HTTPS document_url.",
                    )
                )
    return issues


def _check_units_types_and_bounds(
    observations: Sequence[ObservationRecord],
    metric_map: dict[str, MetricSpec],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for obs in observations:
        spec = metric_map.get(obs.metric_id)
        if spec is None:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_UNKNOWN_METRIC",
                    severity="ERROR",
                    category="unit",
                    entity_ref=obs.observation_id,
                    message=f"Metric '{obs.metric_id}' is not registered in industry metrics.",
                )
            )
            continue

        if obs.canonical_unit != spec.canonical_unit:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_INCONSISTENT_UNIT",
                    severity="ERROR",
                    category="unit",
                    entity_ref=obs.observation_id,
                    message=(
                        f"Observation unit '{obs.canonical_unit}' disagrees with "
                        f"canonical metric unit '{spec.canonical_unit}'."
                    ),
                )
            )

        if obs.raw_unit is not None:
            pair = (obs.raw_unit.strip().upper(), obs.canonical_unit.strip().upper())
            if pair not in UNIT_CONVERSION_FACTORS:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_UNREGISTERED_UNIT_CONVERSION",
                        severity="ERROR",
                        category="unit",
                        entity_ref=obs.observation_id,
                        message=f"Unsupported unit pair {pair[0]} -> {pair[1]}.",
                    )
                )

        if obs.confidence_score is None:
            if not _is_structured_extraction(obs.extraction_method):
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_INVALID_CONFIDENCE",
                        severity="ERROR",
                        category="type",
                        entity_ref=obs.observation_id,
                        message="confidence_score is required for non-structured observations.",
                    )
                )
        elif not (0.0 <= obs.confidence_score <= 1.0):
            issues.append(
                ValidationIssue(
                    rule_id="VAL_INVALID_CONFIDENCE",
                    severity="ERROR",
                    category="type",
                    entity_ref=obs.observation_id,
                    message=f"confidence_score={obs.confidence_score} outside [0.0, 1.0].",
                )
            )

        if obs.canonical_value is not None:
            if not isinstance(obs.canonical_value, (int, float)) or isinstance(obs.canonical_value, bool) or not math.isfinite(obs.canonical_value):
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_NON_FINITE_NUMERIC",
                        severity="ERROR",
                        category="type",
                        entity_ref=obs.observation_id,
                        message=f"canonical_value={obs.canonical_value!r} is not a finite numeric value.",
                    )
                )
                continue
            if spec.expected_min is not None and obs.canonical_value < spec.expected_min:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_BELOW_EXPECTED_MIN",
                        severity="WARNING",
                        category="bounds",
                        entity_ref=obs.observation_id,
                        message=(
                            f"Value {obs.canonical_value} is below expected_min {spec.expected_min}."
                        ),
                    )
                )
            if spec.expected_max is not None and obs.canonical_value > spec.expected_max:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_ABOVE_EXPECTED_MAX",
                        severity="WARNING",
                        category="bounds",
                        entity_ref=obs.observation_id,
                        message=(
                            f"Value {obs.canonical_value} exceeds expected_max {spec.expected_max}."
                        ),
                    )
                )
    return issues


def _check_scope_consistency(
    observations: Sequence[ObservationRecord],
    *,
    valid_scope_groups: Mapping[str, Sequence[str]] | None,
) -> list[ValidationIssue]:
    """Ensure each observation declares a valid scope_group and detect multi-scope metrics."""
    issues: list[ValidationIssue] = []
    by_metric: dict[str, set[str]] = defaultdict(set)

    for obs in observations:
        if not obs.reporting_scope or not obs.scope_group:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MISSING_SCOPE",
                    severity="ERROR",
                    category="scope",
                    entity_ref=obs.observation_id,
                    message="Observation must declare both reporting_scope and scope_group.",
                )
            )
            continue

        by_metric[obs.metric_id].add(obs.scope_group)
        if valid_scope_groups is not None:
            allowed_scopes = valid_scope_groups.get(obs.scope_group)
            if allowed_scopes is None or obs.reporting_scope not in allowed_scopes:
                issues.append(
                    ValidationIssue(
                        rule_id="VAL_INVALID_SCOPE_COMBINATION",
                        severity="ERROR",
                        category="scope",
                        entity_ref=obs.observation_id,
                        message=(
                            f"reporting_scope='{obs.reporting_scope}' is not valid for "
                            f"scope_group='{obs.scope_group}'."
                        ),
                    )
                )

    for metric_id, scope_groups in sorted(by_metric.items()):
        if len(scope_groups) > 1:
            issues.append(
                ValidationIssue(
                    rule_id="VAL_MULTI_SCOPE_METRIC_GUARD",
                    severity="INFO",
                    category="scope",
                    entity_ref=metric_id,
                    message=(
                        f"Metric '{metric_id}' contains {len(scope_groups)} distinct scope_groups "
                        f"({sorted(scope_groups)}). Queries must filter to one scope_group before "
                        f"cross-company benchmarking."
                    ),
                    details={"scope_groups": sorted(scope_groups)},
                )
            )
    return issues


def _check_manual_review_flags(
    observations: Sequence[ObservationRecord],
    confidence_review_threshold: float,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for obs in observations:
        if obs.canonical_value is None:
            continue
        if obs.review_status == "needs_review" or (
            obs.confidence_score is not None and obs.confidence_score < confidence_review_threshold
        ):
            conf_label = f"{obs.confidence_score:.2f}" if obs.confidence_score is not None else "n/a"
            issues.append(
                ValidationIssue(
                    rule_id="VAL_NEEDS_MANUAL_REVIEW",
                    severity="WARNING",
                    category="review",
                    entity_ref=obs.observation_id,
                    message=(
                        f"Observation flagged for review (status={obs.review_status}, "
                        f"confidence={conf_label}): {obs.review_reason}"
                    ),
                )
            )
    return issues


def partition_observations(
    observations: Sequence[ObservationRecord],
    issues: Sequence[ValidationIssue],
) -> tuple[list[ObservationRecord], list[ObservationRecord], list[ObservationRecord]]:
    """Separate observations into `(valid, quarantined_or_unresolved, missing)`.

    - Any observation referenced by an `ERROR` or `WARNING` issue (or already
      flagged `needs_review` / `quarantined`) is quarantined with full provenance.
    - Explicit NULL disclosure records (`review_status == 'missing'`) without
      errors go to `missing`.
    - Remaining clean non-null observations are marked `validation_status='valid'`.
    """
    flagged_ids: set[str] = set()
    for issue in issues:
        if issue.severity not in {"ERROR", "WARNING"}:
            continue
        flagged_ids.add(issue.entity_ref)
        for oid in issue.details.get("observation_ids", []):
            flagged_ids.add(str(oid))

    valid_obs: list[ObservationRecord] = []
    quarantined_obs: list[ObservationRecord] = []
    missing_obs: list[ObservationRecord] = []

    for obs in observations:
        if (
            obs.validation_status == "quarantined"
            or obs.observation_id in flagged_ids
            or obs.review_status == "needs_review"
        ):
            quarantined_obs.append(replace(obs, validation_status="quarantined"))
        elif obs.canonical_value is None and obs.review_status == "missing":
            missing_obs.append(replace(obs, validation_status="missing"))
        else:
            valid_obs.append(replace(obs, validation_status="valid"))

    return valid_obs, quarantined_obs, missing_obs


def assert_comparable_selection(observations: Iterable[ObservationRecord]) -> None:
    """Guardrail helper: raises ValueError if an analytical slice mixes incompatible scope_groups."""
    obs_list = list(observations)
    is_comparable, distinct_groups = check_scope_comparability(o.scope_group for o in obs_list)
    if not is_comparable:
        raise ValueError(
            "Incompatible reporting scopes detected in comparison slice: "
            f"{distinct_groups}. Filter to a single scope_group first."
        )
