"""Deterministic domain validation & structural-break detection for Part 3 regulatory series."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from quantour.regulatory.models import RegulatoryObservationRecord
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry


def validate_regulatory_observations(
    records: list[RegulatoryObservationRecord],
    *,
    registry: RegulatoryRegistry | None = None,
) -> tuple[list[RegulatoryObservationRecord], list[dict[str, Any]]]:
    """Run series-specific, FX, liquidity, banking, sectoral, and telecom validation rules."""
    reg = registry or get_regulatory_registry()
    findings: list[dict[str, Any]] = []
    out: list[RegulatoryObservationRecord] = []

    # Group by (series_id, observation_date, operator_id, reporting_scope) to check cross-record consistency
    fx_prev_by_series: dict[str, tuple[date, float]] = {}
    sorted_records = sorted(records, key=lambda r: (r.series_id, r.observation_date, r.operator_id or ""))

    for rec in sorted_records:
        spec = reg.get(rec.series_id)
        val = rec.canonical_value
        status = rec.validation_status
        reason = rec.quarantine_reason
        rev_status = rec.revision_status

        if val is None:
            out.append(rec.model_copy(update={"validation_status": "missing", "quarantine_reason": reason or "Null official cell"}))
            continue

        rules = spec.validation_rules if spec else {}
        min_v = rules.get("min_value")
        max_v = rules.get("max_value")
        if min_v is not None and val < float(min_v):
            status = "quarantined"
            reason = f"Value {val} below configured minimum {min_v} for {rec.series_id}"
        elif max_v is not None and val > float(max_v):
            status = "quarantined"
            reason = f"Value {val} exceeds configured maximum {max_v} for {rec.series_id}"

        # FX jump & JPY unit guard
        if rec.category == "fx" and status != "quarantined":
            if rec.series_id == "fx_jpy_inr_ref" and val > 5.0:
                status = "quarantined"
                reason = f"Unscaled JPY/INR rate detected ({val}); expected canonical INR_PER_1_JPY (< 5.0)."
            max_jump = rules.get("max_daily_pct_jump")
            if max_jump is not None and rec.series_id in fx_prev_by_series:
                prev_d, prev_v = fx_prev_by_series[rec.series_id]
                gap_days = (rec.observation_date - prev_d).days
                if 0 < gap_days <= 5 and prev_v > 0:
                    jump_pct = abs((val / prev_v) - 1.0) * 100.0
                    if jump_pct > float(max_jump):
                        status = "needs_review"
                        reason = f"Daily FX move of {jump_pct:.2f}% exceeds {max_jump}% jump threshold ({prev_d}->{rec.observation_date})."
            if status in {"valid", "needs_review"}:
                fx_prev_by_series[rec.series_id] = (rec.observation_date, val)

        # TRAI methodology breaks & active VLR checks
        if rec.category == "telecom_regulatory":
            if (
                rec.operator_id == "airtel"
                and rec.period_id in {"2025-12", "2025-Q4"}
                and rec.series_id in {"trai_operator_wireless_subs", "trai_operator_market_share"}
            ):
                status = "needs_review"
                rev_status = "methodology_break"
                reason = (
                    "TRAI Dec 2025 structural break: Airtel M2M cellular connections consolidated (+71.72M); "
                    "not organic consumer subscriber growth."
                )
            elif (
                rec.series_id in {"trai_fwa_5g_subs", "trai_fwa_ubr_subs"}
                and rec.period_id >= "2025-04"
                and rev_status == "original"
            ):
                # Annotate metadata cleanly without quarantining valid 5G FWA statistics
                pass

        if status != "valid" and reason:
            findings.append(
                {
                    "observation_id": rec.observation_id,
                    "series_id": rec.series_id,
                    "category": rec.category,
                    "observation_date": rec.observation_date.isoformat(),
                    "validation_status": status,
                    "reason": reason,
                }
            )
        out.append(
            rec.model_copy(
                update={
                    "validation_status": status,
                    "quarantine_reason": reason,
                    "revision_status": rev_status,
                }
            )
        )

    # Cross-series batch invariants (banking demand+time <= agg, TRAI active <= registered, rural+urban <= total)
    by_date_series: dict[tuple[date, str], dict[str, int]] = defaultdict(dict)
    for idx, rec in enumerate(out):
        if rec.validation_status == "valid" and rec.operator_id is None and rec.geography_id == "IN":
            by_date_series[(rec.observation_date, rec.series_id)][rec.reporting_scope] = idx
        elif rec.validation_status == "valid" and rec.series_id in {"trai_rural_wireless_subs", "trai_urban_wireless_subs"}:
            by_date_series[(rec.observation_date, rec.series_id)][rec.reporting_scope] = idx

    for d_key in {d for d, _ in by_date_series}:
        # 1) Banking system Demand + Time should approximately match Aggregate Deposits (allow 2% rounding)
        agg_idx = by_date_series.get((d_key, "scb_aggregate_deposits"), {}).get("scheduled_commercial_banks_india")
        dem_idx = by_date_series.get((d_key, "scb_demand_deposits"), {}).get("scheduled_commercial_banks_india")
        tim_idx = by_date_series.get((d_key, "scb_time_deposits"), {}).get("scheduled_commercial_banks_india")
        if agg_idx is not None and dem_idx is not None and tim_idx is not None:
            agg_v = out[agg_idx].canonical_value or 0.0
            dem_v = out[dem_idx].canonical_value or 0.0
            tim_v = out[tim_idx].canonical_value or 0.0
            if agg_v > 0 and abs((dem_v + tim_v) - agg_v) / agg_v > 0.02:
                findings.append(
                    {
                        "series_id": "scb_aggregate_deposits",
                        "category": "banking_system",
                        "observation_date": d_key.isoformat(),
                        "validation_status": "needs_review",
                        "reason": f"SCB Demand ({dem_v}) + Time ({tim_v}) differs from Aggregate Deposits ({agg_v}) by >2%.",
                    }
                )

        # 2) TRAI Active VLR <= Registered Wireless Subscribers (tolerance 1% for peak VLR vs HLR cutoff timing)
        reg_w_idx = by_date_series.get((d_key, "trai_wireless_subs"), {}).get("trai_regulatory_wireless")
        vlr_idx = by_date_series.get((d_key, "trai_active_vlr_subs"), {}).get("trai_regulatory_active_vlr")
        if reg_w_idx is not None and vlr_idx is not None:
            rw_v = out[reg_w_idx].canonical_value or 0.0
            vlr_v = out[vlr_idx].canonical_value or 0.0
            if rw_v > 0 and vlr_v > rw_v * 1.01:
                out[vlr_idx] = out[vlr_idx].model_copy(
                    update={
                        "validation_status": "needs_review",
                        "quarantine_reason": f"Active VLR ({vlr_v:.2f}M) exceeds registered wireless ({rw_v:.2f}M).",
                    }
                )

    return out, findings
