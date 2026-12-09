"""Corporate disclosure, action, calendar, and IR provider adapters."""

from __future__ import annotations

from quantour.corporate.providers.base import (
    BaseCorporateProvider,
    CorporateProviderError,
    ProviderBlockedError,
    ProviderFetchResult,
    assert_allowed_url,
    make_stable_id,
    parse_date_flexible,
    parse_exchange_datetime,
    validate_xml_no_dtd,
)
from quantour.corporate.providers.bse import BseCorporateProvider
from quantour.corporate.providers.edgar import EdgarCorporateProvider
from quantour.corporate.providers.ir import OfficialIrProvider, extract_disclosure_links_from_html
from quantour.corporate.providers.nse import NseCorporateProvider
from quantour.corporate.providers.yahoo_actions import YahooActionsProvider

__all__ = [
    "BaseCorporateProvider",
    "BseCorporateProvider",
    "CorporateProviderError",
    "EdgarCorporateProvider",
    "NseCorporateProvider",
    "OfficialIrProvider",
    "ProviderBlockedError",
    "ProviderFetchResult",
    "YahooActionsProvider",
    "assert_allowed_url",
    "extract_disclosure_links_from_html",
    "make_stable_id",
    "parse_date_flexible",
    "parse_exchange_datetime",
    "validate_xml_no_dtd",
]
