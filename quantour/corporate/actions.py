"""Corporate action validation, multi-source reconciliation, and dividend/split analytics."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from quantour.corporate.models import CorporateActionRecord

DIVIDEND_ACTION_TYPES = {"dividend", "interim_dividend", "final_dividend", "special_dividend"}
SPLIT_BONUS_ACTION_TYPES = {"stock_split", "reverse_split", "bonus_issue"}

_PROVIDER_PRIORITY = {
    "nse_corporate": 3,
    "bse_corporate": 2,
    "official_ir": 2,
    "yahoo_actions": 1,
}


def validate_corporate_action(action: CorporateActionRecord) -> CorporateActionRecord:
    """Validate corporate action numeric values, ratios, currencies, and date ordering."""
    notes: list[str] = []
    status: str = "valid"

    if action.action_type in DIVIDEND_ACTION_TYPES:
        if action.dividend_amount is not None and action.dividend_amount <= 0:
            notes.append(f"Non-positive dividend amount ({action.dividend_amount}); quarantined.")
            status = "quarantined"
        if action.dividend_amount is not None and not action.dividend_currency:
            notes.append("Missing dividend currency.")
            if status == "valid":
                status = "warning"

    if action.action_type in {"stock_split", "reverse_split"}:
        if action.split_numerator is not None and action.split_numerator <= 0:
            notes.append("Split numerator must be positive.")
            status = "quarantined"
        if action.split_denominator is not None and action.split_denominator <= 0:
            notes.append("Split denominator must be positive.")
            status = "quarantined"
        if action.split_numerator is None or action.split_denominator is None:
            notes.append("Incomplete split ratio metadata; manual verification recommended.")
            if status == "valid":
                status = "warning"

    if action.buyback_price is not None and action.buyback_price <= 0:
        notes.append("Buyback price must be positive.")
        status = "quarantined"

    if action.rights_subscription_price is not None and action.rights_subscription_price < 0:
        notes.append("Rights subscription price cannot be negative.")
        status = "quarantined"

    if action.ex_date and action.record_date and action.record_date < action.ex_date:
        notes.append(f"Record date ({action.record_date}) precedes ex-date ({action.ex_date}).")
        if status == "valid":
            status = "warning"

    if action.ex_date and action.payment_date and action.payment_date < action.ex_date:
        notes.append(f"Payment date ({action.payment_date}) precedes ex-date ({action.ex_date}).")
        if status == "valid":
            status = "warning"

    return action.model_copy(update={"validation_status": status, "validation_notes": notes})


def _action_bucket(action_type: str) -> str:
    if action_type in DIVIDEND_ACTION_TYPES:
        return "dividend"
    if action_type in {"stock_split", "reverse_split"}:
        return "split"
    if action_type == "bonus_issue":
        return "bonus"
    return action_type


def reconcile_corporate_actions(actions: list[CorporateActionRecord]) -> list[CorporateActionRecord]:
    """Validate and deduplicate corporate actions across NSE, BSE, and Yahoo Finance cross-checks."""
    validated = [validate_corporate_action(a) for a in actions]
    grouped: dict[tuple[str, str, date | None], list[CorporateActionRecord]] = {}

    for act in validated:
        key = (act.entity_id, _action_bucket(act.action_type), act.ex_date or act.effective_date or act.record_date)
        grouped.setdefault(key, []).append(act)

    merged: list[CorporateActionRecord] = []
    for key, bucket_items in grouped.items():
        if key[2] is None and len(bucket_items) > 1:
            # Keep distinct un-dated actions separate unless exact same action_id
            seen: dict[str, CorporateActionRecord] = {}
            for item in bucket_items:
                seen[item.action_id] = item
            merged.extend(seen.values())
            continue

        # Prefer authoritative exchange/IR provider over Yahoo Finance cross-check
        ordered = sorted(
            bucket_items,
            key=lambda x: (
                _PROVIDER_PRIORITY.get(x.primary_provider, 0),
                1 if x.validation_status == "valid" else 0,
                1 if x.revision_status == "revised" else 0,
            ),
            reverse=True,
        )
        primary = ordered[0]
        refs = list(primary.source_references)
        seen_providers = {str(r.get("provider") or "") for r in refs if isinstance(r, dict)}
        if primary.primary_provider not in seen_providers:
            refs.append({"provider": primary.primary_provider, "action_id": primary.action_id})
            seen_providers.add(primary.primary_provider)

        div_amt = primary.dividend_amount
        div_ccy = primary.dividend_currency
        split_num = primary.split_numerator
        split_den = primary.split_denominator
        notes = list(primary.validation_notes)

        for other in ordered[1:]:
            if other.primary_provider not in seen_providers:
                refs.append(
                    {
                        "provider": other.primary_provider,
                        "action_id": other.action_id,
                        "dividend_amount": other.dividend_amount,
                        "split_numerator": other.split_numerator,
                        "split_denominator": other.split_denominator,
                    }
                )
                seen_providers.add(other.primary_provider)
            # Enrich missing split/dividend fields from secondary provider if primary lacked numeric detail
            if div_amt is None and other.dividend_amount is not None:
                div_amt = other.dividend_amount
                div_ccy = other.dividend_currency
            elif div_amt is not None and other.dividend_amount is not None:
                if abs(div_amt - other.dividend_amount) > 0.05:
                    notes.append(
                        f"Cross-provider dividend discrepancy: {primary.primary_provider}={div_amt} vs {other.primary_provider}={other.dividend_amount}"
                    )
            if split_num is None and other.split_numerator is not None:
                split_num = other.split_numerator
                split_den = other.split_denominator

        merged.append(
            primary.model_copy(
                update={
                    "dividend_amount": div_amt,
                    "dividend_currency": div_ccy,
                    "split_numerator": split_num,
                    "split_denominator": split_den,
                    "source_references": refs,
                    "validation_notes": notes,
                }
            )
        )

    return sorted(
        merged,
        key=lambda a: (a.ex_date or a.record_date or a.announcement_date or date(1900, 1, 1)),
        reverse=True,
    )


def compute_corporate_action_analytics(
    entity_id: str,
    actions: list[CorporateActionRecord],
    *,
    latest_price: float | None = None,
    price_as_of: str | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Compute dividend history, trailing DPS, frequency, split/bonus history, and trailing yield."""
    ref_day = as_of_date or date.today()
    cutoff_12m = ref_day - timedelta(days=366)

    active_valid = [
        a
        for a in actions
        if a.entity_id == entity_id
        and a.validation_status != "quarantined"
        and a.revision_status != "cancelled"
    ]

    dividends = [
        a
        for a in active_valid
        if a.action_type in DIVIDEND_ACTION_TYPES and a.dividend_amount is not None and a.dividend_amount > 0
    ]
    dividends.sort(key=lambda a: a.ex_date or a.effective_date or a.record_date or date(1900, 1, 1), reverse=True)

    trailing_divs = [
        a
        for a in dividends
        if (d := (a.ex_date or a.effective_date or a.record_date)) is not None and cutoff_12m <= d <= ref_day
    ]
    trailing_dps = round(sum(a.dividend_amount or 0.0 for a in trailing_divs), 4)

    # Determine frequency from median gap across dividend ex-dates
    div_dates = sorted(
        {d for a in dividends if (d := (a.ex_date or a.effective_date or a.record_date)) is not None}
    )
    if not div_dates:
        frequency = "none"
    elif len(div_dates) == 1:
        frequency = "irregular_or_single"
    else:
        gaps = [(div_dates[i] - div_dates[i - 1]).days for i in range(1, len(div_dates))]
        median_gap = sorted(gaps)[len(gaps) // 2]
        if 70 <= median_gap <= 115:
            frequency = "quarterly"
        elif 150 <= median_gap <= 220:
            frequency = "semi_annual"
        elif 300 <= median_gap <= 420:
            frequency = "annual"
        else:
            frequency = "irregular"

    splits_bonuses = [
        {
            "action_id": a.action_id,
            "action_type": a.action_type,
            "ex_date": str(a.ex_date) if a.ex_date else None,
            "description": a.original_description,
            "split_numerator": a.split_numerator,
            "split_denominator": a.split_denominator,
            "bonus_ratio": a.bonus_ratio,
            "provider": a.primary_provider,
            "sources": [r.get("provider") for r in a.source_references if isinstance(r, dict)],
        }
        for a in active_valid
        if a.action_type in SPLIT_BONUS_ACTION_TYPES
    ]

    trailing_yield_pct: float | None = None
    yield_note = "Dividend yield unavailable: no positive trailing 12M dividends or reference market price."
    if trailing_dps > 0 and latest_price and latest_price > 0:
        trailing_yield_pct = round((trailing_dps / latest_price) * 100.0, 3)
        yield_note = (
            f"Trailing 12M DPS ({trailing_dps:.2f} INR) divided by reference market price ({latest_price:.2f} as of {price_as_of or 'latest'}); "
            "no double-adjustment applied to historical provider series."
        )
    elif not dividends:
        yield_note = "No dividend history recorded for this entity."

    return {
        "entity_id": entity_id,
        "as_of_date": str(ref_day),
        "total_actions": len(active_valid),
        "dividend_count": len(dividends),
        "trailing_12m_dps": trailing_dps if dividends else None,
        "dividend_currency": dividends[0].dividend_currency or "INR" if dividends else None,
        "dividend_frequency": frequency,
        "latest_dividend": (
            {
                "ex_date": str(dividends[0].ex_date) if dividends[0].ex_date else None,
                "amount": dividends[0].dividend_amount,
                "action_type": dividends[0].action_type,
                "description": dividends[0].original_description,
            }
            if dividends
            else None
        ),
        "trailing_dividend_yield_pct": trailing_yield_pct,
        "reference_price": latest_price,
        "reference_price_as_of": price_as_of,
        "yield_note": yield_note,
        "dividend_timeline": [
            {
                "action_id": a.action_id,
                "ex_date": str(a.ex_date) if a.ex_date else None,
                "record_date": str(a.record_date) if a.record_date else None,
                "action_type": a.action_type,
                "dividend_amount": a.dividend_amount,
                "currency": a.dividend_currency or "INR",
                "description": a.original_description,
                "provider": a.primary_provider,
                "validation_status": a.validation_status,
            }
            for a in dividends
        ],
        "splits_and_bonuses": splits_bonuses,
        "other_actions": [
            {
                "action_id": a.action_id,
                "action_type": a.action_type,
                "ex_date": str(a.ex_date) if a.ex_date else None,
                "description": a.original_description,
                "provider": a.primary_provider,
                "validation_status": a.validation_status,
                "validation_notes": a.validation_notes,
            }
            for a in active_valid
            if a.action_type not in DIVIDEND_ACTION_TYPES and a.action_type not in SPLIT_BONUS_ACTION_TYPES
        ],
    }
