"""Registry of available Quantour industry adapters.

Adding a future vertical (banking, IT services, retail) requires creating an
adapter package under `quantour/industries/<name>/` and registering it here.
"""

from __future__ import annotations

from quantour.industries.base import IndustryAdapter


SUPPORTED_INDUSTRIES: tuple[str, ...] = ("telecom", "banking")


def list_supported_industries() -> list[str]:
    """Return the list of currently implemented industry adapter IDs."""
    return list(SUPPORTED_INDUSTRIES)


def get_adapter(industry_id: str) -> IndustryAdapter:
    """Return the configured adapter instance for `industry_id`."""
    normalized = industry_id.strip().lower()
    if normalized == "telecom":
        from quantour.industries.telecom.extractor import TelecomAdapter

        return TelecomAdapter()
    if normalized == "banking":
        from quantour.industries.banking.extractor import BankingAdapter

        return BankingAdapter()

    supported = list_supported_industries()
    raise ValueError(
        f"Unsupported industry '{industry_id}'. Registered adapters: {supported}. "
        "Future Phase 2+ adapters: banking, it_services, retail."
    )
