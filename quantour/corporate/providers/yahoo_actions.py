"""Yahoo Finance corporate actions (dividends, splits) and tentative earnings calendar cross-check."""

from __future__ import annotations

from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from quantour.corporate.models import (
    CorporateActionRecord,
    EarningsCalendarEventRecord,
    CorporateEntitySpec,
    ProviderConfigSpec,
    ProviderHealthStatus,
)
from quantour.corporate.providers.base import (
    BaseCorporateProvider,
    ProviderFetchResult,
    make_stable_id,
    parse_date_flexible,
)


def _ratio_to_split_terms(ratio: float) -> tuple[float, float]:
    """Convert yfinance split factor (e.g. 2.0 for 2:1 or 0.5 for 1:2) to numerator/denominator."""
    if ratio <= 0:
        return 1.0, 1.0
    frac = Fraction(str(ratio)).limit_denominator(100)
    return float(frac.numerator), float(frac.denominator)


class YahooActionsProvider(BaseCorporateProvider):
    """Cross-check provider wrapping local yfinance dividends, splits, and tentative calendar dates."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        ticker_factory: Any | None = None,
        cache_root: Path | None = None,
    ) -> None:
        super().__init__(config, cache_root=cache_root)
        self._ticker_factory = ticker_factory

    def _get_ticker(self, symbol: str) -> Any:
        if self._ticker_factory is not None:
            return self._ticker_factory(symbol)
        import yfinance as yf  # lazy import so startup stays lightweight

        return yf.Ticker(symbol)

    def health_check(self) -> ProviderHealthStatus:
        now = datetime.now(UTC)
        try:
            ticker = self._get_ticker("HDFCBANK.NS")
            cal = ticker.calendar
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="healthy",
                http_status=200,
                checked_at_utc=now,
                message=f"Yahoo Finance corporate actions/calendar active (sample keys: {len(cal or {})}).",
                capabilities=self.config.supported_capabilities,
            )
        except Exception as exc:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="degraded",
                http_status=None,
                checked_at_utc=now,
                message=f"Yahoo corporate actions check failed: {type(exc).__name__}",
                capabilities=self.config.supported_capabilities,
            )

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> ProviderFetchResult:
        res = ProviderFetchResult(provider_id=self.provider_id)
        if not entity.market_symbol:
            return res

        try:
            ticker = self._get_ticker(entity.market_symbol)
            divs = ticker.dividends
            splits = ticker.splits
            cal = ticker.calendar
            res.requests_made += 1
            res.mark_succeeded("actions")
            res.mark_succeeded("calendar")
        except Exception as exc:
            msg = f"yahoo_actions ({entity.entity_id}): {type(exc).__name__}: {exc}"
            res.warnings.append(msg)
            res.mark_failed("actions", msg)
            res.mark_failed("calendar", msg)
            return res

        currency = "INR" if entity.market_symbol.endswith((".NS", ".BO")) else entity.reporting_currency

        if divs is not None and len(divs) > 0:
            for ts, val in divs.items():
                ex_d = parse_date_flexible(ts)
                if ex_d is None:
                    continue
                if from_date and ex_d < from_date:
                    continue
                if to_date and ex_d > to_date:
                    continue
                amt = float(val)
                if amt <= 0:
                    continue
                res.actions.append(
                    CorporateActionRecord(
                        action_id=make_stable_id("act", entity.entity_id, self.provider_id, "dividend", str(ex_d), f"{amt:.4f}"),
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        instrument_id=entity.instrument_id,
                        action_type="dividend",
                        original_description=f"Yahoo Finance Dividend cross-check ({currency} {amt:g} per share)",
                        ex_date=ex_d,
                        effective_date=ex_d,
                        dividend_amount=amt,
                        dividend_currency=currency,
                        primary_provider=self.provider_id,
                        confirmation_status="completed" if ex_d <= date.today() else "confirmed",
                        source_references=[{"provider": self.provider_id, "symbol": entity.market_symbol}],
                    )
                )

        if splits is not None and len(splits) > 0:
            for ts, val in splits.items():
                ex_d = parse_date_flexible(ts)
                if ex_d is None:
                    continue
                if from_date and ex_d < from_date:
                    continue
                if to_date and ex_d > to_date:
                    continue
                factor = float(val)
                if factor <= 0:
                    continue
                num, den = _ratio_to_split_terms(factor)
                a_type = "reverse_split" if factor < 1.0 else "stock_split"
                res.actions.append(
                    CorporateActionRecord(
                        action_id=make_stable_id("act", entity.entity_id, self.provider_id, a_type, str(ex_d), f"{num}:{den}"),
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        instrument_id=entity.instrument_id,
                        action_type=a_type,
                        original_description=f"Yahoo Finance Split cross-check ({num:g}:{den:g}, factor={factor:g})",
                        ex_date=ex_d,
                        effective_date=ex_d,
                        split_numerator=num,
                        split_denominator=den,
                        primary_provider=self.provider_id,
                        confirmation_status="completed" if ex_d <= date.today() else "confirmed",
                        source_references=[{"provider": self.provider_id, "symbol": entity.market_symbol}],
                    )
                )

        if isinstance(cal, dict):
            earnings_dates = cal.get("Earnings Date")
            if isinstance(earnings_dates, list):
                for raw_dt in earnings_dates[:2]:
                    sched_d = parse_date_flexible(raw_dt)
                    if sched_d is None:
                        continue
                    res.calendar.append(
                        EarningsCalendarEventRecord(
                            calendar_event_id=make_stable_id("cal", entity.entity_id, self.provider_id, "earnings_release", str(sched_d)),
                            entity_id=entity.entity_id,
                            company_id=entity.company_id,
                            event_type="earnings_release",
                            title=f"{entity.display_name}: Tentative Earnings Window ({entity.market_symbol})",
                            scheduled_date=sched_d,
                            timezone_name="Asia/Kolkata",
                            confirmation_status="tentative",
                            announcement_source=self.provider_id,
                            methodology_note="Tentative schedule from Yahoo Finance calendar; await official NSE/BSE board meeting notice.",
                        )
                    )

        return res
