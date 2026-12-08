"""Optional local-only yfinance acquisition for personal research."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from importlib.metadata import version
import json
import re
import time
from typing import Any

from quantour.providers.cache import Acquisition, ProviderCache, ProviderError, json_bytes

_STATEMENT_METHODS = {
    "income": "get_income_stmt",
    "balance": "get_balance_sheet",
    "cashflow": "get_cash_flow",
}
_MARKET_FIELDS = (
    "quoteType", "exchange", "currency", "financialCurrency", "marketCap",
    "regularMarketPrice", "regularMarketTime", "sharesOutstanding",
    "regularMarketChange", "regularMarketChangePercent", "regularMarketVolume",
    "regularMarketPreviousClose", "regularMarketOpen", "regularMarketDayHigh",
    "regularMarketDayLow", "fiftyTwoWeekHigh", "fiftyTwoWeekLow",
)
INTRADAY_PERIODS = {"1m": "1d", "5m": "5d"}


class YahooFinanceProvider:
    def __init__(self, cache: ProviderCache, *, ticker_factory: Callable[[str], Any] | None = None) -> None:
        self.cache = cache
        self._ticker_factory = ticker_factory

    def acquire(
        self, symbol: str, dataset: str, *, start: date | None = None, end: date | None = None,
        frequency: str = "quarterly", interval: str = "5m", offline: bool = False, refresh: bool = False,
    ) -> Acquisition:
        """Fetch one small Yahoo dataset. Cache access works without yfinance installed."""
        symbol = symbol.strip().upper()
        if not re.fullmatch(r"[A-Z0-9.^=\-]{1,25}", symbol):
            raise ValueError("Supply a valid Yahoo ticker symbol.")
        if dataset not in {"prices", "intraday", "quote", *_STATEMENT_METHODS}:
            raise ValueError(f"Unknown Yahoo dataset: {dataset}.")
        if frequency not in {"yearly", "quarterly"}:
            raise ValueError("Statement frequency must be yearly or quarterly.")
        if dataset == "prices":
            if start is None or end is None or start >= end:
                raise ValueError("Prices require start and exclusive end dates in ascending order.")
        elif start is not None or end is not None:
            raise ValueError("Start and end apply only to historical prices.")
        if dataset == "intraday" and interval not in INTRADAY_PERIODS:
            raise ValueError("Intraday prices support 1m and 5m bars.")

        key: dict[str, Any] = {"symbol": symbol, "dataset": dataset}
        if dataset == "prices":
            key.update(start=start.isoformat(), end=end.isoformat(), interval="1d", auto_adjust=False)
        if dataset == "intraday":
            key.update(period=INTRADAY_PERIODS[interval], interval=interval, auto_adjust=False)
        if dataset in _STATEMENT_METHODS:
            key["frequency"] = frequency
        suffix = "history/" if dataset in {"prices", "intraday"} else "financials/" if dataset in _STATEMENT_METHODS else ""
        source = f"https://finance.yahoo.com/quote/{symbol}/{suffix}"

        def fetch() -> bytes:
            factory = self._ticker_factory
            package_version = None
            if factory is None:
                try:
                    import yfinance
                except ImportError as exc:
                    raise ProviderError("Install Quantour's optional [market] extra for live Yahoo acquisition.") from exc
                factory = yfinance.Ticker
                package_version = version("yfinance")

            for attempt in range(2):
                try:
                    payload = self._download(factory(symbol), dataset, start, end, frequency, interval)
                    return json_bytes({"yfinance_version": package_version, **payload})
                except ProviderError:
                    raise
                except Exception as exc:
                    name = type(exc).__name__
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    limited = name == "YFRateLimitError" or status == 429
                    transient = (
                        limited or status in {500, 502, 503, 504}
                        or name in {"Timeout", "TimeoutError", "ConnectTimeout", "ReadTimeout", "ConnectionError"}
                    )
                    if limited:
                        raise ProviderError(
                            f"Yahoo rate-limited {dataset} for {symbol}. Retry later.",
                            transient=True,
                        ) from exc
                    if not transient or attempt == 1:
                        # Provider exceptions may contain session URLs. Keep them out of the cache and CLI.
                        raise ProviderError(
                            f"Yahoo {dataset} for {symbol} failed ({name}).",
                            transient=transient,
                        ) from exc
                    time.sleep(2)
            raise AssertionError("Retry loop did not complete.")

        def parse(payload: bytes) -> dict[str, Any]:
            data = json.loads(payload)
            if not isinstance(data, dict) or not data.get("records"):
                raise ValueError(f"No Yahoo {dataset} data returned for {symbol}.")
            if not isinstance(data["records"], list) or not all(isinstance(r, dict) for r in data["records"]):
                raise ValueError("Yahoo response records have an unexpected shape.")
            return data

        artifact = self.cache.acquire("yahoo", key, source, fetch, parse, offline=offline, refresh=refresh)
        data = parse(artifact.read())
        return Acquisition("yahoo", dataset, symbol, (artifact,), [
            {**record, "entity_id": symbol, "source_sha256": artifact.sha256,
             "yfinance_version": data.get("yfinance_version")}
            for record in data["records"]
        ], restricted=True, metadata=data.get("metadata", {}))

    @staticmethod
    def _download(ticker: Any, dataset: str, start: date | None, end: date | None, frequency: str, interval: str):
        metadata = {}
        if dataset in {"prices", "intraday"}:
            history_window = (
                {"start": start.isoformat(), "end": end.isoformat(), "interval": "1d"}
                if start is not None and end is not None
                else {"period": INTRADAY_PERIODS[interval], "interval": interval}
            )
            frame = ticker.history(
                **history_window,
                auto_adjust=False, actions=False, timeout=10, raise_errors=True,
            )
            chart = ticker.get_history_metadata()
            currency = chart.get("currency")
            if dataset == "intraday":
                metadata = {
                    key: value.isoformat() if isinstance(value, date) else value
                    for key, value in chart.items()
                    if key in (*_MARKET_FIELDS, "exchangeTimezoneName", "previousClose", "chartPreviousClose")
                }
            records = [
                {"date": period, "currency": currency, "interval": history_window["interval"], "auto_adjust": False,
                 "scope": None, **dict(zip(columns, values, strict=True))}
                for columns, period, values in _frame_rows(frame)
            ]
        elif dataset == "quote":
            quote = ticker.get_info()
            records = [{key: quote[key] for key in _MARKET_FIELDS if quote.get(key) is not None}]
            if not records[0]:
                records = []
        else:
            frame = getattr(ticker, _STATEMENT_METHODS[dataset])(freq=frequency)
            if frame.empty:
                raise ValueError("Empty statement data.")
            currency = ticker.get_info().get("financialCurrency")
            records = [
                {"metric": name, "value": value, "period_end": period[:10],
                 "period_start": None, "frequency": frequency,
                 "period_type": "instant" if dataset == "balance" else "duration",
                 "reporting_currency": currency, "scope": "unknown"}
                for columns, period, values in _frame_rows(frame.T)
                for name, value in zip(columns, values, strict=True)
                if value is not None
            ]
        return {"records": records, **({"metadata": metadata} if metadata else {})}


def _frame_rows(frame: Any):
    """Keep timestamp offsets and represent missing values as JSON null."""
    split = json.loads(frame.to_json(orient="split", date_format="iso", double_precision=15))
    for index, values in zip(frame.index, split["data"], strict=True):
        yield split["columns"], index.isoformat(), values
