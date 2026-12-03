"""Provider adapters exercise the cache and parsing without external requests."""

from datetime import date
from hashlib import sha256
import json

import pandas as pd
import pytest

from quantour.cli import main
from quantour.providers import EdgarProvider, NseXbrlProvider, ProviderCache, ProviderError, YahooFinanceProvider
from quantour.providers.cache import HttpTransport


def test_edgar_keeps_periods_accessions_and_raw_units_on_offline_replay(tmp_path):
    class Transport:
        urls = []

        def get(self, url, *, user_agent):
            assert "research@example.org" in user_agent
            self.urls.append(url)
            if "submissions" in url:
                return json.dumps({
                    "cik": "0000320193", "filings": {
                        "recent": {"accessionNumber": ["0000320193-24-000001"], "form": ["10-Q"],
                                   "reportDate": ["2024-06-29"], "filingDate": ["2024-08-01"]},
                    },
                }).encode()
            return json.dumps({"cik": 320193, "facts": {"us-gaap": {"NetIncomeLoss": {"units": {
                "USD": [
                    {"start": "2024-03-31", "end": "2024-06-29", "val": 1,
                     "accn": "0000320193-24-000001", "filed": "2024-08-01", "fp": "Q3", "fy": 2024},
                    {"start": "2023-10-01", "end": "2024-06-29", "val": 8,
                     "accn": "0000320193-24-000001", "filed": "2024-08-01"},
                ],
            }}}}}).encode()

    cache = ProviderCache(tmp_path)
    transport = Transport()
    provider = EdgarProvider(cache, user_agent="Quantour Tests research@example.org", transport=transport)
    facts = provider.facts(320193)
    filings = provider.submissions("0000320193")
    assert transport.urls == [
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
        "https://data.sec.gov/submissions/CIK0000320193.json",
    ]
    assert facts.review_status == "needs_review"
    assert [row["period_start"] for row in facts.records] == ["2024-03-31", "2023-10-01"]
    assert facts.records[0]["scope"] == "filing_entity"
    assert facts.records[0]["currency"] == "USD"
    assert filings.records[0]["filing_url"].endswith("/000032019324000001/0000320193-24-000001-index.html")
    replay = EdgarProvider(cache).facts("320193", offline=True)
    assert replay.records == facts.records
    assert replay.artifacts[0].sha256 == facts.artifacts[0].sha256
    assert replay.artifacts[0].cache_status == "cached"


def test_cache_verifies_hits_retains_refreshes_and_reports_stale(tmp_path):
    cache = ProviderCache(tmp_path)
    key = {"symbol": "test"}
    src = "https://example.org/filing"

    def down():
        raise ProviderError("rate-limited", transient=True)

    initial = cache.acquire("test", key, src, lambda: b'{"version":1}', json.loads)
    stale = cache.acquire("test", key, src, down, json.loads, refresh=True)
    assert stale.cache_status == "stale"
    assert stale.sha256 == initial.sha256
    assert stale.warning == "rate-limited"
    newer = cache.acquire("test", key, src, lambda: b'{"version":2}', json.loads, refresh=True)
    assert initial.read() != newer.read()
    assert newer.sha256 == sha256(newer.read()).hexdigest()
    newer.path.write_text("corrupt")
    with pytest.raises(ProviderError, match="checksum mismatch"):
        cache.acquire("test", key, src, down, json.loads, offline=True)
    with pytest.raises(ProviderError, match="No cached"):
        cache.acquire("test", {"symbol": "other"}, src, down, json.loads, offline=True)


def test_http_honors_retry_after_and_stops_when_access_is_denied(monkeypatch):
    class Response:
        content = b"{}"

        def __init__(self, status, headers=None):
            self.status_code, self.headers = status, headers or {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    class Session:
        def __init__(self, responses):
            self.responses = iter(responses)
            self.calls = 0

        def get(self, *args, **kwargs):
            self.calls += 1
            assert kwargs["timeout"] == (5, 25)
            return next(self.responses)

    sleeps = []
    monkeypatch.setattr("quantour.providers.cache.time.sleep", sleeps.append)
    session = Session([Response(429, {"Retry-After": "3"}), Response(200)])
    assert HttpTransport(session).get("https://example.org", user_agent="Tests") == b"{}"
    assert 3 in sleeps
    for status, headers in ((403, {}), (429, {"Retry-After": "120"})):
        session = Session([Response(status, headers)])
        with pytest.raises(ProviderError, match=f"HTTP {status}"):
            HttpTransport(session).get("https://example.org", user_agent="Tests")
        assert session.calls == 1


def test_nse_discovers_catalog_filings_and_replays_original_xbrl(tmp_path, capsys):
    catalog = tmp_path / "export.csv"
    url = "https://nsearchives.nseindia.in/corporate/xbrl/whole_filing.xml"
    catalog.write_text(
        "SYMBOL,QUARTER END DATE,CONSOLIDATED / Standalone,XBRL,BROADCAST DATE/TIME\n"
        f"XYZ,30-Sep-2026,Standalone,{url},20-Oct-2026 14:30:00\n"
        f"XYZ,30-Jun-2026,Consolidated,{url.replace('whole', 'group')},20-Jul-2026 14:30:00\n"
        "XYZ,30-Sep-2026,Standalone,https://example.org/test.xml,20-Oct-2026 14:30:00\n"
    )
    xbrl = tmp_path / "whole.xml"
    xbrl.write_text('''<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:t="urn:taxonomy"
                        xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
        <context id="q"><entity><identifier scheme="urn:nse">XYZ</identifier></entity>
            <period><startDate>2026-07-01</startDate><endDate>2026-09-30</endDate></period></context>
        <unit id="inr"><measure>iso4217:INR</measure></unit>
        <t:Symbol contextRef="q">XYZ</t:Symbol>
        <t:NatureOfReportStandaloneConsolidated contextRef="q">Standalone</t:NatureOfReportStandaloneConsolidated>
        <t:Revenue contextRef="q" unitRef="inr" decimals="-3">100000</t:Revenue>
    </xbrl>''')
    provider = NseXbrlProvider(ProviderCache(tmp_path / "cache"))
    listings = provider.discover(catalog, "xyz", start=date(2026, 9, 30))
    assert [r["filing_url"] for r in listings.records] == [url]
    filing = listings.records[0]
    assert filing["filed_at"] == "20-Oct-2026 14:30:00"
    facts = provider.facts(filing, xbrl)
    row = facts.records[0]
    assert (row["scope"], row["period_start"], row["currency"], row["value"]) == (
        "standalone", "2026-07-01", "INR", "100000",
    )
    assert row["catalog_sha256"] == listings.artifacts[0].sha256
    assert row["source_sha256"] == facts.artifacts[0].sha256

    with pytest.raises(ProviderError, match="accounting scope"):
        provider.facts({**filing, "scope": "consolidated"}, xbrl, refresh=True)
    catalog.unlink()
    xbrl.unlink()
    assert provider.discover(catalog, "XYZ", start=date(2026, 9, 30), offline=True).records == listings.records
    assert provider.facts(filing, xbrl, offline=True).records == facts.records
    assert main([
        "acquire", "nse", "XYZ", "--catalog", str(catalog), "--period-end", "2026-09-30",
        "--xbrl", str(xbrl), "--cache-dir", str(tmp_path / "cache"), "--offline",
    ]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["record_count"] == 1
    assert summary["restricted"] is True
    assert "records" not in summary


def test_nse_discovers_from_authorized_delivery_feed_without_scraping_website(tmp_path):
    class Transport:
        def get(self, url, *, user_agent, accept):
            assert url == "https://delivery.example.org/nse.csv"
            assert accept == "text/csv"
            return (
                b"Symbol,Quarter End Date,XBRL,Consolidated / Standalone\n"
                b"XYZ,30-Sep-2026,https://nsearchives.nseindia.in/corporate/xbrl/xyz.xml,Standalone\n"
            )

    cache = ProviderCache(tmp_path)
    provider = NseXbrlProvider(cache, transport=Transport())
    url = "https://delivery.example.org/nse.csv"
    discovery = provider.discover(url, "xyz")
    assert discovery.records[0]["scope"] == "standalone"
    assert discovery.artifacts[0].source_url == url
    assert NseXbrlProvider(cache).discover(url, "xyz", offline=True).records == discovery.records
    with pytest.raises(ValueError, match="authorized delivery feed"):
        provider.discover("https://www.nseindia.in/api/corporate-integrated-filing", "xyz")


def test_yahoo_caches_prices_statement_currency_and_quote_separately(tmp_path):
    class Ticker:
        def history(self, **kwargs):
            assert (kwargs["start"], kwargs["end"], kwargs["auto_adjust"]) == ("2025-10-01", "2025-10-08", False)
            assert kwargs["interval"] == "1d"
            return pd.DataFrame({"Close": [10.0], "Volume": [250]}, index=pd.DatetimeIndex(["2025-10-01"], tz="America/New_York"))

        def get_history_metadata(self):
            return {"currency": "GBP"}

        def get_income_stmt(self, *, freq):
            assert freq == "quarterly"
            return pd.DataFrame({pd.Timestamp("2025-09-30"): [125.0, float("nan")]}, index=["Revenue", "NetIncome"])

        def get_info(self):
            return {"currency": "GBP", "financialCurrency": "USD", "marketCap": 123, "regularMarketTime": 1759478400}

    cache = ProviderCache(tmp_path)
    provider = YahooFinanceProvider(cache, ticker_factory=lambda _symbol: Ticker())
    dates = {"start": date(2025, 10, 1), "end": date(2025, 10, 8)}
    prices = provider.acquire("TST", "prices", **dates)
    statement = provider.acquire("TST", "income")
    quotes = provider.acquire("TST", "quote")
    assert prices.records[0]["currency"] == "GBP"
    assert prices.records[0]["date"].endswith("-04:00")
    assert statement.records[0]["reporting_currency"] == "USD"
    assert statement.records[0]["scope"] == "unknown"
    assert statement.records[0]["period_end"] == "2025-09-30"
    assert len(statement.records) == 1
    assert quotes.records[0]["regularMarketTime"] == 1759478400
    for result in (prices, statement, quotes):
        assert result.restricted and result.review_status == "needs_review"
    replay = YahooFinanceProvider(cache).acquire("TST", "prices", offline=True, **dates)
    assert replay.records == prices.records
    assert replay.artifacts[0].cache_status == "cached"
