import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import sys
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pandas as pd

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.providers import ProviderCache, ProviderError, YahooFinanceProvider
from quantour.providers.market import MarketFeed


class StubTicker:
    def history(self, **params):
        assert params["interval"] == "5m"
        assert params["period"] == "5d"
        return pd.DataFrame(
            {"Open": [110.0], "High": [115.0], "Low": [105.0], "Close": [112.0], "Volume": [1280]},
            index=pd.DatetimeIndex(["2026-12-07 15:25:00"], tz="Asia/Kolkata"),
        )

    def get_history_metadata(self):
        return {
            "currency": "INR",
            "exchangeTimezoneName": "Asia/Kolkata",
            "regularMarketPrice": 112.4,
            "regularMarketTime": "2026-12-07T15:29:59+05:30",
            "regularMarketDayHigh": 115,
        }


def test_market_stream_status_and_offline_replay(tmp_path, monkeypatch):
    provider = YahooFinanceProvider(ProviderCache(tmp_path), ticker_factory=lambda symbol: StubTicker())
    first = provider.acquire("JPL.NS", "intraday")
    assert first.restricted
    assert first.metadata["currency"] == "INR"
    assert first.records[0]["date"] == "2026-12-07T15:25:00+05:30"
    feed = MarketFeed(provider=provider)

    async def mock_stream():
        feed._stream_status = "connected"
        await asyncio.Event().wait()

    monkeypatch.setattr(feed, "_stream", mock_stream)

    async def exercise():
        utc_now = datetime.now(timezone.utc)
        feed._accept_tick({"id": "JPL.NS", "time": (utc_now - timedelta(minutes=4)).timestamp(), "price": 119})
        settled = await feed.snapshot("JPL.NS")
        assert settled.quote_status == "snapshot"
        assert settled.quote.price == 112.4
        feed._accept_tick({"id": "JPL.NS", "time": str(int(utc_now.timestamp() * 1000)), "price": 113.2})
        feed._accept_tick({"id": "JPL.NS", "time": (utc_now - timedelta(seconds=1)).timestamp(), "price": 113.7})
        live = await feed.snapshot("JPL.NS")
        assert live.quote_status == "live"
        assert live.quote.price == 113.2
        cached = await feed.snapshot("JPL.NS", offline=True)
        assert cached.quote_status == "cached"
        assert cached.stream_status == "off"
        assert cached.quote.price == 112.4
        assert cached.bars == live.bars
        assert cached.bars[0].volume == 1280
        await feed.close()

    asyncio.run(exercise())


def test_market_reuses_saved_bars_on_provider_rate_limit(tmp_path, monkeypatch):
    cache = ProviderCache(tmp_path)
    seed = YahooFinanceProvider(cache, ticker_factory=lambda symbol: StubTicker())
    cached = seed.acquire("JPL.NS", "intraday")
    stale = replace(cached, artifacts=(replace(cached.artifacts[0], retrieved_at="2026-01-01T00:00:00Z"),))
    requests = []

    def fail_refresh(symbol, dataset, *, interval, offline=False, refresh=False):
        if offline:
            return stale
        requests.append(symbol)
        raise ProviderError(f"Yahoo rate-limited intraday for {symbol}. Retry later.", transient=True)

    feed = MarketFeed(provider=seed)
    monkeypatch.setattr(seed, "acquire", fail_refresh)
    feed._stream_status = "unavailable"

    async def exercise():
        first = await feed.snapshot("JPL.NS")
        assert first.quote_status == "cached"
        assert "rate-limited" in first.warning
        await feed.snapshot("HDFCBANK.NS")
        assert requests == ["JPL.NS"]

    asyncio.run(exercise())


def test_market_api_requires_local_opt_in_and_loopback(tmp_path):
    route = "/api/v1/local/market?symbol=JPL.NS&offline=true"
    for settings in (
        ApiSettings(deployment_mode="local", local_market_enabled=False),
        ApiSettings(deployment_mode="public", local_market_enabled=True),
    ):
        app = create_app(settings)
        assert all(getattr(item, "path", None) != "/api/v1/local/market" for item in app.routes)

    app = create_app(ApiSettings(local_market_enabled=True))
    provider = YahooFinanceProvider(ProviderCache(tmp_path), ticker_factory=lambda symbol: StubTicker())
    provider.acquire("JPL.NS", "intraday")
    app.state.local_market = MarketFeed(provider=provider)
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 3232)) as client:
        response = client.get(route, headers={"Origin": "http://localhost:3000"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json()["quote_status"] == "cached"
        assert {item["symbol"] for item in response.json()["watchlist"]} >= {"JPL.NS", "RELIANCE.NS"}
        assert client.get(route, headers={"Origin": "https://quantour.vercel.app"}).status_code == 404
        assert client.get(route, headers={"Host": "quantour.example"}).status_code == 404
        assert client.get(route, headers={"X-Forwarded-Host": "quantour.example"}).status_code == 404
    with TestClient(app, base_url="http://localhost:8000", client=("192.0.2.1", 3232)) as client:
        assert client.get(route).status_code == 404


def test_market_stream_stops_when_provider_handles_cancellation(tmp_path, monkeypatch):
    class StubSocket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def subscribe(self, symbols):
            assert "JPL.NS" in symbols

        async def listen(self, callback):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass  # The provider closes the underlying socket and returns normally.

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(AsyncWebSocket=lambda **kwargs: StubSocket()))
    provider = YahooFinanceProvider(ProviderCache(tmp_path), ticker_factory=lambda symbol: StubTicker())
    feed = MarketFeed(provider=provider)

    async def exercise():
        await feed.snapshot("JPL.NS")
        assert feed._stream_status == "connected"
        await asyncio.wait_for(feed.close(), timeout=1)
        assert feed._stream_status == "off"

    asyncio.run(exercise())


def test_lse_holidays_include_christmas_and_boxing_day():
    from quantour.market.calendar import evaluate_market_session

    # Friday 2026-12-25 11:00 UTC is Christmas Day -> LSE must be closed
    xmas = evaluate_market_session("lse", now_utc=datetime(2026, 12, 25, 11, 0, tzinfo=timezone.utc))
    assert xmas.state == "closed_holiday"
    assert xmas.is_open is False

    # Monday 2026-12-28 11:00 UTC is UK Boxing Day substitute -> LSE closed
    boxing = evaluate_market_session("lse", now_utc=datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc))
    assert boxing.state == "closed_holiday"
    assert boxing.is_open is False

    # Thursday 2026-12-24 11:00 UTC -> LSE regular open before 12:30 early close
    eve_open = evaluate_market_session("lse", now_utc=datetime(2026, 12, 24, 11, 0, tzinfo=timezone.utc))
    assert eve_open.state == "regular"
    assert eve_open.is_open is True

    # Thursday 2026-12-24 14:00 UTC -> LSE closed after 12:30 Christmas Eve early close
    eve_closed = evaluate_market_session("lse", now_utc=datetime(2026, 12, 24, 14, 0, tzinfo=timezone.utc))
    assert eve_closed.state == "closed_after_hours"
    assert eve_closed.is_open is False


def test_stream_subscription_replacement_and_silent_reconnect():
    from quantour.market.yahoo_client import MarketStreamManager

    events_log: list[tuple[str, list[str]]] = []
    conn_count = 0

    class RecoverySocket:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            self.closed = True
            return False

        async def subscribe(self, symbols):
            events_log.append((f"sub_{self.idx}", list(symbols)))

        async def unsubscribe(self, symbols):
            events_log.append((f"unsub_{self.idx}", list(symbols)))

        async def close(self):
            self.closed = True

        async def listen(self, callback):
            if self.idx == 1:
                # Connection 1 goes silent (emits nothing) until watchdog closes & reconnects
                while not self.closed:
                    await asyncio.sleep(0.02)
                return
            # Connection 2 delivers a tick on replaced subscription
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            callback({"id": "HDFCBANK.NS", "price": 875.5, "time": now_ms})
            while not self.closed:
                await asyncio.sleep(0.02)

    def _factory():
        nonlocal conn_count
        conn_count += 1
        return RecoverySocket(conn_count)

    async def exercise():
        mgr = MarketStreamManager(
            websocket_factory=_factory,
            heartbeat_timeout_seconds=0.12,
            reconnect_base_delay_seconds=0.05,
            max_reconnect_delay_seconds=0.1,
        )
        await mgr.start(["BHARTIARTL.NS", "RELIANCE.NS"], force_even_if_closed=True)
        await asyncio.sleep(0.04)
        # Replacing subscription drops old symbols cleanly
        await mgr.start(["HDFCBANK.NS"], force_even_if_closed=True)
        assert mgr.subscribed_symbols == {"HDFCBANK.NS"}
        assert any(kind == "unsub_1" and syms == ["BHARTIARTL.NS", "RELIANCE.NS"] for kind, syms in events_log)

        # Silent connection #1 exceeds heartbeat timeout -> reconnects as #2 & resumes streaming
        deadline = asyncio.get_running_loop().time() + 3.0
        while mgr.state != "streaming" and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        assert conn_count >= 2
        assert mgr.reconnect_attempts >= 1
        assert mgr.state == "streaming"
        assert "HDFCBANK.NS" in mgr.latest_ticks
        await mgr.stop()

    asyncio.run(exercise())


def test_open_period_candle_finality_nov_date_filter_and_ytd_eligibility(tmp_path):
    from quantour.market.analytics import analyze_instrument_candles
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import normalize_history_dataframe

    reg = get_instrument_registry()
    jpl = reg.require("JPL.NS")

    # 1. Today's daily/weekly/monthly candles during open NSE trading (14:00 IST) remain provisional
    open_now_utc = datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)  # 14:00 IST
    daily_df = pd.DataFrame(
        {
            "Open": [1380.0, 1400.0],
            "High": [1405.0, 1412.0],
            "Low": [1375.0, 1396.0],
            "Close": [1398.0, 1409.0],
            "Adj Close": [1398.0, 1409.0],
            "Volume": [100_000.0, 45_000.0],
        },
        index=pd.DatetimeIndex(["2026-12-07 00:00:00", "2026-12-08 00:00:00"], tz="Asia/Kolkata"),
    )
    bars_open = normalize_history_dataframe(jpl, daily_df, interval="1d", acquired_at_utc=open_now_utc)
    assert bars_open[0].is_provisional is False and bars_open[0].is_finalized is True
    assert bars_open[1].is_provisional is True and bars_open[1].is_finalized is False

    # Same 1d bar fetched after NSE 15:30 IST close becomes finalized
    closed_now_utc = datetime(2026, 12, 8, 10, 10, tzinfo=timezone.utc)  # 15:40 IST
    bars_closed = normalize_history_dataframe(jpl, daily_df, interval="1d", acquired_at_utc=closed_now_utc)
    assert bars_closed[1].is_provisional is False and bars_closed[1].is_finalized is True

    # 2. Mid-year Oct listing return is NOT mislabeled as YTD
    oct_start = datetime(2026, 10, 28, 0, 0, tzinfo=timezone.utc)
    short_bars = []
    for i in range(25):
        dt = oct_start + timedelta(days=i)
        px = 1350.0 + i * 2.0
        short_bars.append(
            normalize_history_dataframe(
                jpl,
                pd.DataFrame(
                    {"Open": [px], "High": [px + 3], "Low": [px - 3], "Close": [px + 1], "Adj Close": [px + 1], "Volume": [50_000.0]},
                    index=pd.DatetimeIndex([dt], tz="UTC"),
                ),
                interval="1d",
                acquired_at_utc=closed_now_utc,
            )[0]
        )
    rep = analyze_instrument_candles(jpl, short_bars, interval="1d")
    assert rep.returns["ytd"].status == "insufficient_data"
    assert rep.returns["ytd"].return_pct is None
    assert rep.returns["since_available_start"].status == "ok"

    # 3. November date-range query must NOT overlay December streaming candles
    svc = MarketService(db_path=tmp_path / "date_filter.duckdb")
    svc.ensure_initialized()
    nov_df = pd.DataFrame(
        {"Open": [2000.0], "High": [2020.0], "Low": [1990.0], "Close": [2010.0], "Adj Close": [2010.0], "Volume": [80_000.0]},
        index=pd.DatetimeIndex(["2026-11-28 09:15:00"], tz="Asia/Kolkata"),
    )
    airtel = reg.require("BHARTIARTL.NS")
    svc.store.upsert_candles(normalize_history_dataframe(airtel, nov_df, interval="5m", acquired_at_utc=closed_now_utc))
    svc.stream.accept_tick(
        {"id": "BHARTIARTL.NS", "price": 2045.0, "time": int(datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc).timestamp() * 1000)},
        now_utc=datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc),
    )
    nov_res = svc.get_candles(
        "BHARTIARTL.NS",
        interval="5m",
        start_utc="2026-11-01",
        end_utc="2026-11-30",
        include_provisional=True,
        offline=True,
    )
    assert nov_res["bar_count"] == 1
    assert all(b.timestamp_exchange.startswith("2026-11") for b in nov_res["candles"])
    assert nov_res["provisional_included"] is False


def test_analyst_all_eight_plan_questions_and_mcp_snapshot_offline_default():
    import inspect
    from quantour.intelligence.market_analyst import is_local_market_question
    from quantour.mcp.server import create_mcp_server

    plan_questions = [
        "Compare HDFC Bank and ICICI Bank's one-month performance.",
        "How has Airtel performed against Nifty 50?",
        "Which tracked banking stock has the highest historical volatility?",
        "Show the latest available Nifty Bank price.",
        "Compare Jio Platforms and Reliance Industries.",
        "Calculate the 20-day moving average for HDFC Bank.",
        "Identify unusually high trading volume in the tracked instruments.",
        "Compare year-to-date performance across the banking watchlist.",
        "What is HDFC's 20-day moving average?",
        "Show the one-month HDFC–ICICI comparison.",
    ]
    for q in plan_questions:
        ok, specs = is_local_market_question(q)
        assert ok is True and specs, f"Failed market routing for: {q}"

    # Audited fundamental KPI queries remain untouched
    assert is_local_market_question("What was HDFC Bank Net Interest Income in 2026-Q3?")[0] is False
    assert is_local_market_question("Rank HDFC Bank, ICICI Bank, and Axis Bank by lowest Gross NPA ratio in 2026-Q3")[0] is False

    # Verify get_local_market_snapshot defaults to offline=True & closed open_world_hint
    from quantour.mcp.config import QuantourMCPConfig
    from pathlib import Path
    repo_db = Path(__file__).resolve().parents[1] / "data" / "processed" / "quantour.duckdb"
    srv = create_mcp_server(QuantourMCPConfig(db_path=repo_db, rag_retrieval_mode="bm25_only", rag_embedding_backend="disabled"), local_market=True)

    async def _check():
        tools = {t.name: t for t in await srv.list_tools()}
        snap = tools["get_local_market_snapshot"]
        assert snap.annotations is not None
        assert snap.annotations.open_world_hint is False
        assert snap.input_schema["properties"]["offline"]["default"] is True

    asyncio.run(_check())


def test_candle_precedence_missing_tick_ts_ytd_baseline_and_date_filtered_indicators(tmp_path):
    from quantour.market.analytics import analyze_instrument_candles
    from quantour.market.models import MarketCandleRecord
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import MarketStreamManager

    reg = get_instrument_registry()
    jpl = reg.require("JPL.NS")
    hdfc = reg.require("HDFCBANK.NS")

    # 1. Finalized candle never deleted by replaying older provisional OR sending both in one batch
    svc = MarketService(db_path=tmp_path / "precedence.duckdb")
    svc.ensure_initialized()
    t_past = datetime(2026, 11, 10, 4, 30, tzinfo=timezone.utc)
    fin_bar = MarketCandleRecord(
        instrument_id=jpl.instrument_id,
        symbol=jpl.symbol,
        interval="5m",
        timestamp_utc=t_past,
        timestamp_exchange="2026-11-10T10:00:00+05:30",
        open=1390.0,
        high=1395.0,
        low=1388.0,
        close=1392.0,
        volume=10_000.0,
        is_provisional=False,
        is_finalized=True,
        adjustment_policy="raw_unadjusted",
        data_source="yahoo_finance",
    )
    prov_bar = fin_bar.model_copy(
        update={
            "close": 1391.0,
            "is_provisional": True,
            "is_finalized": False,
            "data_source": "yahoo_websocket",
            "tick_count": 3,
        }
    )
    svc.store.upsert_candles([fin_bar])
    svc.store.upsert_candles([prov_bar])  # replay provisional at same finalized timestamp
    after_replay = svc.store.get_candles(jpl.symbol, "5m", include_provisional=True)
    assert len(after_replay) == 1
    assert after_replay[0].is_finalized is True and after_replay[0].is_provisional is False
    assert after_replay[0].close == 1392.0

    # Mixed batch containing both provisional and finalized for a new timestamp keeps finalized
    t_past2 = datetime(2026, 11, 10, 4, 35, tzinfo=timezone.utc)
    fin2 = fin_bar.model_copy(update={"timestamp_utc": t_past2, "timestamp_exchange": "2026-11-10T10:05:00+05:30", "close": 1396.0})
    prov2 = prov_bar.model_copy(update={"timestamp_utc": t_past2, "timestamp_exchange": "2026-11-10T10:05:00+05:30", "close": 1394.0})
    svc.store.upsert_candles([prov2, fin2])
    rows2 = svc.store.get_candles(jpl.symbol, "5m", start_utc=t_past2, limit=1, include_provisional=True)
    assert len(rows2) == 1
    assert rows2[0].is_finalized is True and rows2[0].close == 1396.0

    # 2. Tick missing provider timestamp is rejected instead of using local clock
    mgr = MarketStreamManager(registry=reg)
    assert mgr.accept_tick({"id": "HDFCBANK.NS", "price": 872.0}) is None
    assert mgr.dropped_ticks.get("missing_tick_timestamp") == 1
    assert "HDFCBANK.NS" not in mgr.latest_ticks

    # 3. YTD uses previous calendar year's closing bar; starting Jan 14 must NOT report YTD
    bars_jan_only = [
        MarketCandleRecord(
            instrument_id=hdfc.instrument_id,
            symbol=hdfc.symbol,
            interval="1d",
            timestamp_utc=datetime(2026, 1, 14, 0, 0, tzinfo=timezone.utc) + timedelta(days=i),
            timestamp_exchange=(datetime(2026, 1, 14, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata")) + timedelta(days=i)).isoformat(),
            open=100.0,
            high=102.0,
            low=99.0,
            close=100.0 + i,
            volume=1000.0,
            is_provisional=False,
            is_finalized=True,
        )
        for i in range(5)
    ]
    rep_no_prev_yr = analyze_instrument_candles(hdfc, bars_jan_only, interval="1d")
    assert rep_no_prev_yr.returns["ytd"].status == "insufficient_data"

    prev_close_bar = MarketCandleRecord(
        instrument_id=hdfc.instrument_id,
        symbol=hdfc.symbol,
        interval="1d",
        timestamp_utc=datetime(2025, 12, 30, 18, 30, tzinfo=timezone.utc),
        timestamp_exchange="2025-12-31T00:00:00+05:30",
        open=98.0,
        high=101.0,
        low=97.0,
        close=100.0,
        volume=1000.0,
        is_provisional=False,
        is_finalized=True,
    )
    jan2_bar = prev_close_bar.model_copy(
        update={
            "timestamp_utc": datetime(2026, 1, 1, 18, 30, tzinfo=timezone.utc),
            "timestamp_exchange": "2026-01-02T00:00:00+05:30",
            "close": 105.0,
        }
    )
    dec_bar = prev_close_bar.model_copy(
        update={
            "timestamp_utc": datetime(2026, 12, 7, 18, 30, tzinfo=timezone.utc),
            "timestamp_exchange": "2026-12-08T00:00:00+05:30",
            "close": 120.0,
        }
    )
    rep_with_prev_yr = analyze_instrument_candles(hdfc, [prev_close_bar, jan2_bar, dec_bar], interval="1d")
    assert rep_with_prev_yr.returns["ytd"].status == "ok"
    assert rep_with_prev_yr.returns["ytd"].start_timestamp == "2025-12-31T00:00:00+05:30"
    assert rep_with_prev_yr.returns["ytd"].return_pct == 20.0

    # 4. Date-filtered indicators must restrict calculation to selected [start, end] window
    nov_and_dec = [
        MarketCandleRecord(
            instrument_id=jpl.instrument_id,
            symbol=jpl.symbol,
            interval="1d",
            timestamp_utc=datetime(2026, 11, 1, 18, 30, tzinfo=timezone.utc) + timedelta(days=i),
            timestamp_exchange=(datetime(2026, 11, 2, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata")) + timedelta(days=i)).isoformat(),
            open=1350.0 + i,
            high=1355.0 + i,
            low=1345.0 + i,
            close=1350.0 + i,
            volume=50_000.0,
            is_provisional=False,
            is_finalized=True,
        )
        for i in range(36)  # spans Nov 2 through Dec 7
    ]
    svc.store.upsert_candles(nov_and_dec)
    nov_ind = svc.get_indicators(jpl.symbol, interval="1d", start_utc="2026-11-01", end_utc="2026-11-30", offline=True)
    assert nov_ind.end_timestamp is not None
    assert nov_ind.end_timestamp.startswith("2026-11")
    assert all(pt.timestamp_exchange.startswith("2026-11") for pt in nov_ind.series)


def test_reverse_acquisition_finalized_replay_dec1_ytd_and_partial_range_refresh(tmp_path):
    from quantour.market.analytics import analyze_instrument_candles
    from quantour.market.models import MarketCandleRecord
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import BatchDownloadResult, YahooMarketClient

    reg = get_instrument_registry()
    jpl = reg.require("JPL.NS")

    # 1. Newer finalized candle is preserved when an older finalized version is replayed
    svc = MarketService(db_path=tmp_path / "monotonic.duckdb")
    svc.ensure_initialized()
    ts = datetime(2026, 11, 20, 18, 30, tzinfo=timezone.utc)
    newer = MarketCandleRecord(
        instrument_id=jpl.instrument_id,
        symbol=jpl.symbol,
        interval="1d",
        timestamp_utc=ts,
        timestamp_exchange="2026-11-21T00:00:00+05:30",
        open=1400.0,
        high=1410.0,
        low=1395.0,
        close=1408.0,
        volume=100_000.0,
        is_provisional=False,
        is_finalized=True,
        acquired_at_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
    )
    older = newer.model_copy(
        update={
            "close": 1380.0,
            "acquired_at_utc": datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc),
        }
    )
    svc.store.upsert_candles([newer])
    svc.store.upsert_candles([older])
    rows = svc.store.get_candles(jpl.symbol, "1d", start_utc=ts, limit=1, include_provisional=False)
    assert len(rows) == 1
    assert rows[0].close == 1408.0

    # Mixed single-batch reverse-order [newer, older] also keeps newer
    ts2 = ts + timedelta(days=1)
    newer2 = newer.model_copy(update={"timestamp_utc": ts2, "timestamp_exchange": "2026-11-22T00:00:00+05:30", "close": 1412.0})
    older2 = older.model_copy(update={"timestamp_utc": ts2, "timestamp_exchange": "2026-11-22T00:00:00+05:30", "close": 1375.0})
    svc.store.upsert_candles([newer2, older2])
    rows2 = svc.store.get_candles(jpl.symbol, "1d", start_utc=ts2, limit=1, include_provisional=False)
    assert len(rows2) == 1
    assert rows2[0].close == 1412.0

    # 2. Incomplete Dec 1 prior-year daily bar must NOT count as YTD baseline
    dec1_only = MarketCandleRecord(
        instrument_id=jpl.instrument_id,
        symbol=jpl.symbol,
        interval="1d",
        timestamp_utc=datetime(2025, 11, 30, 18, 30, tzinfo=timezone.utc),
        timestamp_exchange="2025-12-01T00:00:00+05:30",
        open=1300.0,
        high=1310.0,
        low=1295.0,
        close=1305.0,
        volume=50_000.0,
        is_provisional=False,
        is_finalized=True,
    )
    dec_curr = dec1_only.model_copy(
        update={
            "timestamp_utc": datetime(2026, 12, 7, 18, 30, tzinfo=timezone.utc),
            "timestamp_exchange": "2026-12-08T00:00:00+05:30",
            "close": 1403.0,
        }
    )
    rep_dec1 = analyze_instrument_candles(jpl, [dec1_only, dec_curr], interval="1d")
    assert rep_dec1.returns["ytd"].status == "insufficient_data"
    assert rep_dec1.returns["ytd"].return_pct is None
    assert any("insufficient_data" in w and "year-end closing bar" in w for w in rep_dec1.warnings)

    # Monthly 1mo Dec bar representing full-month close DOES remain valid YTD baseline
    rep_1mo = analyze_instrument_candles(
        jpl,
        [dec1_only.model_copy(update={"interval": "1mo"}), dec_curr.model_copy(update={"interval": "1mo"})],
        interval="1mo",
    )
    assert rep_1mo.returns["ytd"].status == "ok"

    # 3. Refreshing a partly cached November range MUST invoke provider even inside TTL and warn if still incomplete
    svc_part = MarketService(db_path=tmp_path / "partial_nov.duckdb", candle_ttl_seconds=3600)
    svc_part.ensure_initialized()
    nov28_only = MarketCandleRecord(
        instrument_id=jpl.instrument_id,
        symbol=jpl.symbol,
        interval="1d",
        timestamp_utc=datetime(2026, 11, 27, 18, 30, tzinfo=timezone.utc),
        timestamp_exchange="2026-11-28T00:00:00+05:30",
        open=1390.0,
        high=1395.0,
        low=1385.0,
        close=1392.0,
        volume=40_000.0,
        is_provisional=False,
        is_finalized=True,
    )
    # Seed 1 bar so provider status last_refresh_utc is brand new (stale == False)
    svc_part.store.upsert_candles([nov28_only])

    calls: list[tuple[str, str]] = []

    class PartialClient(YahooMarketClient):
        def fetch_candles_batch(self, symbols, *, interval, period=None, start_utc=None, end_utc=None, adjustment_policy="raw_unadjusted"):
            calls.append((symbols[0], interval))
            # Return empty/no additional bars -> history remains partial
            return BatchDownloadResult(candles_by_symbol={symbols[0]: []}, errors_by_symbol={}, rate_limited=False)

    svc_part.client = PartialClient(registry=reg)
    res_part = svc_part.get_candles(
        jpl.symbol,
        interval="1d",
        start_utc="2026-11-01",
        end_utc="2026-11-30",
        refresh=True,
        offline=False,
    )
    assert calls == [(jpl.symbol, "1d")]
    assert res_part["bar_count"] == 1
    assert res_part["status"] == "partial"
    assert res_part["warning"] and "Partial historical coverage" in res_part["warning"]

    # When provider subsequently fills November history on refresh=True, coverage becomes complete & warning clears
    nov_fill = [
        nov28_only.model_copy(
            update={
                "timestamp_utc": datetime(2026, 11, d, 18, 30, tzinfo=timezone.utc) - timedelta(days=1),
                "timestamp_exchange": f"2026-11-{d:02d}T00:00:00+05:30",
            }
        )
        for d in range(2, 30)
        if date(2026, 11, d).weekday() < 5
    ]

    class CompleteClient(YahooMarketClient):
        def fetch_candles_batch(self, symbols, *, interval, period=None, start_utc=None, end_utc=None, adjustment_policy="raw_unadjusted"):
            calls.append((symbols[0], interval))
            return BatchDownloadResult(candles_by_symbol={symbols[0]: nov_fill}, errors_by_symbol={}, rate_limited=False)

    svc_part.client = CompleteClient(registry=reg)
    res_full = svc_part.get_candles(
        jpl.symbol,
        interval="1d",
        start_utc="2026-11-01",
        end_utc="2026-11-30",
        refresh=True,
        offline=False,
    )
    assert len(calls) == 2
    assert res_full["status"] == "ok"
    assert res_full["bar_count"] >= 18
    assert res_full["warning"] is None


def test_ytd_strict_year_end_and_coverage_limit_vs_sparse_minute(tmp_path):
    from quantour.market.analytics import analyze_instrument_candles
    from quantour.market.models import MarketCandleRecord
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import BatchDownloadResult, YahooMarketClient

    reg = get_instrument_registry()
    nsei = reg.require("^NSEI")
    n225 = reg.require("^N225")
    jpl = reg.require("JPL.NS")

    def _bar(spec, iv, ex_iso, close, utc_dt=None):
        dt_local = datetime.fromisoformat(ex_iso)
        return MarketCandleRecord(
            instrument_id=spec.instrument_id,
            symbol=spec.symbol,
            interval=iv,
            timestamp_utc=utc_dt or dt_local.astimezone(timezone.utc),
            timestamp_exchange=ex_iso,
            open=close * 0.995,
            high=close * 1.005,
            low=close * 0.99,
            close=close,
            volume=100_000.0,
            is_provisional=False,
            is_finalized=True,
        )

    # 1. Dec 26 as the ONLY late-December daily candle on NSE must NOT qualify as YTD baseline
    dec26_only = _bar(nsei, "1d", "2025-12-26T00:00:00+05:30", 26042.30)
    curr_2026 = _bar(nsei, "1d", "2026-12-08T00:00:00+05:30", 25935.40)
    rep_dec26 = analyze_instrument_candles(nsei, [dec26_only, curr_2026], interval="1d")
    assert rep_dec26.returns["ytd"].status == "insufficient_data"
    assert rep_dec26.returns["ytd"].return_pct is None

    # 2. Weekly YTD on NSE must reject both 2025-12-22 (closes Dec 26) and 2025-12-29 (closes Jan 2)
    wk_dec22 = _bar(nsei, "1wk", "2025-12-22T00:00:00+05:30", 26042.30)
    wk_dec29 = _bar(nsei, "1wk", "2025-12-29T00:00:00+05:30", 26328.55)
    wk_curr = _bar(nsei, "1wk", "2026-12-07T00:00:00+05:30", 25935.40)
    rep_nsei_wk = analyze_instrument_candles(nsei, [wk_dec22, wk_dec29, wk_curr], interval="1wk")
    assert rep_nsei_wk.returns["ytd"].status == "insufficient_data"
    assert rep_nsei_wk.returns["ytd"].return_pct is None

    # On TSE (^N225), Dec 31 and Jan 1-3 are holidays, so 2025-12-29 weekly bar closes on 2025-12-30 (true year-end!)
    tse_wk_29 = _bar(n225, "1wk", "2025-12-29T00:00:00+09:00", 50339.48)
    tse_wk_curr = _bar(n225, "1wk", "2026-12-07T00:00:00+09:00", 52000.00)
    rep_n225_wk = analyze_instrument_candles(n225, [tse_wk_29, tse_wk_curr], interval="1wk")
    assert rep_n225_wk.returns["ytd"].status == "ok"
    assert rep_n225_wk.returns["ytd"].start_timestamp == "2025-12-29T00:00:00+09:00"

    # 3. Fully cached 21-bar range read with limit=5 inside TTL must make ZERO provider calls & emit no warning
    svc = MarketService(db_path=tmp_path / "cov_limit.duckdb", candle_ttl_seconds=3600)
    svc.ensure_initialized()
    nov_weekdays = [
        _bar(jpl, "1d", f"2026-11-{d:02d}T00:00:00+05:30", 1400.0 + d)
        for d in range(1, 31)
        if date(2026, 11, d).weekday() < 5
    ]
    assert len(nov_weekdays) == 21
    svc.store.upsert_candles(nov_weekdays)

    calls: list[tuple[str, str]] = []

    class CountingClient(YahooMarketClient):
        def fetch_candles_batch(self, symbols, *, interval, period=None, start_utc=None, end_utc=None, adjustment_policy="raw_unadjusted"):
            calls.append((symbols[0], interval))
            return BatchDownloadResult(candles_by_symbol={symbols[0]: []}, errors_by_symbol={}, rate_limited=False)

    svc.client = CountingClient(registry=reg)
    lim5 = svc.get_candles(
        jpl.symbol,
        interval="1d",
        start_utc="2026-11-01",
        end_utc="2026-11-30",
        limit=5,
        refresh=False,
        offline=False,
    )
    assert calls == []
    assert lim5["bar_count"] == 5
    assert lim5["status"] == "cached"
    assert lim5["warning"] is None

    # 4. Trading day with only ONE cached 1m bar MUST produce a coverage warning (bounded & unbounded)
    svc_min = MarketService(db_path=tmp_path / "sparse_1m.duckdb", candle_ttl_seconds=3600)
    svc_min.ensure_initialized()
    single_min = _bar(jpl, "1m", "2026-12-04T09:15:00+05:30", 1399.0)
    svc_min.store.upsert_candles([single_min])

    res_bounded = svc_min.get_candles(
        jpl.symbol,
        interval="1m",
        start_utc="2026-12-04",
        end_utc="2026-12-04",
        offline=True,
    )
    assert res_bounded["bar_count"] == 1
    assert res_bounded["status"] == "partial"
    assert res_bounded["warning"] and "Partial historical coverage" in res_bounded["warning"]

    res_unbounded = svc_min.get_candles(jpl.symbol, interval="1m", offline=True)
    assert res_unbounded["bar_count"] == 1
    assert res_unbounded["status"] == "partial"
    assert res_unbounded["warning"] and "Partial historical coverage" in res_unbounded["warning"]

    # 5. Provisional Dec 31 candle must NOT qualify as finalized year-end baseline
    dec31_prov = _bar(nsei, "1d", "2025-12-31T00:00:00+05:30", 26129.60).model_copy(
        update={"is_provisional": True, "is_finalized": False}
    )
    rep_prov_ytd = analyze_instrument_candles(nsei, [dec31_prov, curr_2026], interval="1d")
    assert rep_prov_ytd.returns["ytd"].status == "insufficient_data"

    # 6. Multi-day interior gap in 1d range (head & tail both present, mid-month week missing) warns
    svc_mid = MarketService(db_path=tmp_path / "mid_gap.duckdb", candle_ttl_seconds=3600)
    svc_mid.ensure_initialized()
    nov_with_hole = [b for b in nov_weekdays if not ("2026-11-16" <= b.timestamp_exchange[:10] <= "2026-11-20")]
    svc_mid.store.upsert_candles(nov_with_hole)
    mid_res = svc_mid.get_candles(
        jpl.symbol,
        interval="1d",
        start_utc="2026-11-01",
        end_utc="2026-11-30",
        offline=True,
    )
    assert mid_res["status"] == "partial"
    assert mid_res["warning"] and "Partial historical coverage" in mid_res["warning"]


def test_historical_end_date_excludes_bars_closing_after_cutoff(tmp_path):
    from quantour.market.models import MarketCandleRecord
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService

    reg = get_instrument_registry()
    nsei = reg.require("^NSEI")
    dji = reg.require("^DJI")
    n225 = reg.require("^N225")

    def _bar(spec, iv, ex_iso, close):
        dt_local = datetime.fromisoformat(ex_iso)
        return MarketCandleRecord(
            instrument_id=spec.instrument_id,
            symbol=spec.symbol,
            interval=iv,
            timestamp_utc=dt_local.astimezone(timezone.utc),
            timestamp_exchange=ex_iso,
            open=close * 0.995,
            high=close * 1.005,
            low=close * 0.99,
            close=close,
            volume=100_000.0,
            is_provisional=False,
            is_finalized=True,
        )

    svc = MarketService(db_path=tmp_path / "end_cutoff.duckdb", candle_ttl_seconds=3600)
    svc.ensure_initialized()

    # 1. Nifty 50 1wk: 2025-12-22 closes Dec 26; 2025-12-29 closes Jan 2 (after 2025-12-31!)
    svc.store.upsert_candles(
        [
            _bar(nsei, "1wk", "2025-12-15T00:00:00+05:30", 25966.40),
            _bar(nsei, "1wk", "2025-12-22T00:00:00+05:30", 26042.30),
            _bar(nsei, "1wk", "2025-12-29T00:00:00+05:30", 26328.55),
            _bar(dji, "1wk", "2025-12-24T00:00:00-05:00", 48367.06),
            _bar(dji, "1wk", "2025-12-31T00:00:00-05:00", 49462.08),
            _bar(n225, "1wk", "2025-12-29T00:00:00+09:00", 50339.48),
            _bar(nsei, "1mo", "2025-10-01T00:00:00+05:30", 25722.10),
            _bar(nsei, "1mo", "2025-11-01T00:00:00+05:30", 26202.95),
            _bar(nsei, "1mo", "2025-12-01T00:00:00+05:30", 26129.60),
        ]
    )

    wk_res = svc.get_candles(
        nsei.symbol,
        interval="1wk",
        start_utc="2025-12-15",
        end_utc="2025-12-31",
        offline=True,
    )
    assert [c.timestamp_exchange[:10] for c in wk_res["candles"]] == ["2025-12-15", "2025-12-22"]
    assert wk_res["candles"][-1].close == 26042.30
    assert wk_res["warning"] is None

    wk_ind = svc.get_indicators(
        nsei.symbol,
        interval="1wk",
        start_utc="2025-12-15",
        end_utc="2025-12-31",
        offline=True,
    )
    assert wk_ind.end_timestamp == "2025-12-22T00:00:00+05:30"
    assert wk_ind.latest_indicators.close == 26042.30

    weekly_open = "2025-12-29T00:00:00+05:30"
    wk_point = svc.get_candles(
        nsei.symbol, interval="1wk", start_utc=weekly_open, end_utc=weekly_open, offline=True,
    )
    assert wk_point["candles"] == []

    # Wednesday-anchored ^DJI 2025-12-31 weekly bar spans Jan 6 -> excluded on 2025-12-31 cutoff
    dji_res = svc.get_candles(dji.symbol, interval="1wk", end_utc="2025-12-31", offline=True)
    assert [c.timestamp_exchange[:10] for c in dji_res["candles"]] == ["2025-12-24"]

    # TSE ^N225 2025-12-29 weekly bar closes Dec 30 -> validly included on 2025-12-31 cutoff
    n225_res = svc.get_candles(n225.symbol, interval="1wk", end_utc="2025-12-31", offline=True)
    assert [c.timestamp_exchange[:10] for c in n225_res["candles"]] == ["2025-12-29"]

    # 2. Monthly query ending 2025-12-15 must NOT return 2025-12-01 (whose close is Dec 31!)
    mo_mid = svc.get_candles(
        nsei.symbol,
        interval="1mo",
        start_utc="2025-10-01",
        end_utc="2025-12-15",
        limit=1,
        offline=True,
    )
    assert [c.timestamp_exchange[:10] for c in mo_mid["candles"]] == ["2025-11-01"]
    assert mo_mid["candles"][-1].close == 26202.95
    assert mo_mid["warning"] is None

    mo_ind_mid = svc.get_indicators(
        nsei.symbol,
        interval="1mo",
        start_utc="2025-10-01",
        end_utc="2025-12-15",
        offline=True,
    )
    assert mo_ind_mid.end_timestamp == "2025-11-01T00:00:00+05:30"
    assert mo_ind_mid.latest_indicators.close == 26202.95

    # Including full December closes 2025-12-31 -> returns 2025-12-01
    mo_full = svc.get_candles(
        nsei.symbol,
        interval="1mo",
        start_utc="2025-10-01",
        end_utc="2025-12-31",
        offline=True,
    )
    assert [c.timestamp_exchange[:10] for c in mo_full["candles"]] == ["2025-10-01", "2025-11-01", "2025-12-01"]
    assert mo_full["warning"] is None


def test_historical_cutoff_preserves_exchange_date_and_exact_timestamp_semantics(tmp_path):
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import normalize_history_dataframe

    svc = MarketService(db_path=tmp_path / "timestamp_cutoffs.duckdb")
    svc.ensure_initialized()
    nsei = svc.registry.require("^NSEI")
    frame = pd.DataFrame(
        {"Open": [26000.0], "High": [26300.0], "Low": [25900.0], "Close": [26129.60]},
        index=pd.DatetimeIndex(["2025-12-31"], tz="Asia/Kolkata"),
    )
    svc.store.upsert_candles(normalize_history_dataframe(nsei, frame, interval="1d"))

    for cutoff in ("2025-12-31T00:00:00", "2025-12-31T15:29:59.999999+05:30"):
        assert svc.get_candles(nsei.symbol, end_utc=cutoff, offline=True)["candles"] == []
    for cutoff in ("2025-12-31", "2025-12-31T15:30:00+05:30"):
        candles = svc.get_candles(nsei.symbol, end_utc=cutoff, offline=True)["candles"]
        assert [bar.close for bar in candles] == [26129.60]

    fx = svc.registry.require("USDINR=X")
    frame.index = pd.DatetimeIndex(["2025-12-31T23:59:00"], tz="Europe/London")
    svc.store.upsert_candles(normalize_history_dataframe(fx, frame, interval="1m"))
    candles = svc.get_candles(fx.symbol, interval="1m", end_utc="2025-12-31", offline=True)["candles"]
    assert [bar.timestamp_utc.isoformat() for bar in candles] == ["2025-12-31T23:59:00+00:00"]


def test_bounded_download_does_not_overwrite_full_historical_candles(tmp_path):
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import YahooMarketClient, normalize_history_dataframe

    svc = MarketService(db_path=tmp_path / "bounded_download.duckdb")
    svc.ensure_initialized()
    nsei = svc.registry.require("^NSEI")
    frame = pd.DataFrame(
        {
            "Open": [26000.0, 26000.0],
            "High": [26300.0, 26400.0],
            "Low": [25900.0, 25900.0],
            "Close": [26042.30, 26328.55],
        },
        index=pd.DatetimeIndex(["2025-12-22", "2025-12-29"], tz="Asia/Kolkata"),
    )
    cached = normalize_history_dataframe(nsei, frame, interval="1wk")
    svc.store.upsert_candles([cached[-1]])

    # A provider may aggregate only the trades available through the requested end date.
    truncated = frame.copy()
    truncated.loc[truncated.index[-1], "Close"] = 26129.60
    svc.client = YahooMarketClient(download_fn=lambda symbols, **kwargs: truncated)

    bounded = svc.get_candles(
        nsei.symbol, interval="1wk", start_utc="2025-12-22", end_utc="2025-12-31", refresh=True,
    )
    assert [bar.close for bar in bounded["candles"]] == [26042.30]
    assert svc.get_candles(nsei.symbol, interval="1wk", offline=True)["candles"][-1].close == 26328.55

    backfill = svc.backfill_history(
        [nsei.symbol], intervals=["1wk"], start_utc=cached[0].timestamp_utc,
        end_utc=datetime.fromisoformat("2025-12-31T23:59:59.999999+05:30"),
    )
    assert backfill["bars_written"] == 1
    assert svc.get_candles(nsei.symbol, interval="1wk", offline=True)["candles"][-1].close == 26328.55


def test_hkex_early_close_cas_holidays_and_cme_ny_weekend_dst() -> None:
    from quantour.market.calendar import evaluate_market_session

    # HKEX half-day eve (Christmas Eve 2026): 12:00 HKT is open, 12:05 HKT is CAS after_market, 12:30 HKT is closed (not lunch break)
    assert evaluate_market_session("hkex", now_utc=datetime(2026, 12, 24, 4, 0, tzinfo=timezone.utc)).state == "regular"
    cas_half = evaluate_market_session("hkex", now_utc=datetime(2026, 12, 24, 4, 5, tzinfo=timezone.utc))
    assert cas_half.state == "after_market" and not cas_half.is_open
    closed_half = evaluate_market_session("hkex", now_utc=datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc))
    assert closed_half.state == "closed_after_hours" and "half-day" in closed_half.reason
    # Regular HKEX Closing Auction Session (16:00-16:10 HKT) + 2027 holiday
    assert evaluate_market_session("hkex", now_utc=datetime(2026, 12, 23, 8, 5, tzinfo=timezone.utc)).state == "after_market"
    assert evaluate_market_session("hkex", now_utc=datetime(2027, 6, 9, 2, 0, tzinfo=timezone.utc)).state == "closed_holiday"

    # CME Globex & FX follow America/New_York EST/EDT weekend rules cleanly across DST
    assert evaluate_market_session("cme_futures", now_utc=datetime(2026, 1, 18, 22, 30, tzinfo=timezone.utc)).state == "closed_weekend"
    assert evaluate_market_session("cme_futures", now_utc=datetime(2026, 1, 18, 23, 5, tzinfo=timezone.utc)).is_open is True
    assert evaluate_market_session("cme_futures", now_utc=datetime(2026, 7, 17, 21, 5, tzinfo=timezone.utc)).state == "closed_weekend"
    assert evaluate_market_session("fx_24x5", now_utc=datetime(2026, 7, 17, 21, 5, tzinfo=timezone.utc)).state == "closed_weekend"
    assert evaluate_market_session("cme_futures", now_utc=datetime(2026, 4, 3, 14, 0, tzinfo=timezone.utc)).state == "closed_holiday"
    assert evaluate_market_session("cme_futures", now_utc=datetime(2026, 11, 27, 19, 0, tzinfo=timezone.utc)).state == "closed_after_hours"


def test_trading_session_windows_cme_early_close_hkex_half_day_and_ny_weekend() -> None:
    from quantour.market.calendar import trading_session_windows

    # Thanksgiving 2026 (Thu 2026-11-26): CME halts 13:00-18:00 ET (18:00-23:00 UTC)
    assert (
        trading_session_windows(
            "cme_futures",
            datetime(2026, 11, 26, 18, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 26, 22, 59, tzinfo=timezone.utc),
        )
        == []
    )
    # Day after Thanksgiving 2026 (Fri 2026-11-27): CME closes early at 13:45 ET (18:45 UTC)
    assert (
        trading_session_windows(
            "cme_futures",
            datetime(2026, 11, 27, 18, 45, tzinfo=timezone.utc),
            datetime(2026, 11, 27, 23, 59, tzinfo=timezone.utc),
        )
        == []
    )
    # Sunday-only query strictly before reopen (05:00Z..18:00Z on 2026-01-18) must report zero active windows
    assert (
        trading_session_windows(
            "cme_futures",
            datetime(2026, 1, 18, 5, 0, tzinfo=timezone.utc),
            datetime(2026, 1, 18, 18, 0, tzinfo=timezone.utc),
        )
        == []
    )
    assert (
        trading_session_windows(
            "fx_24x5",
            datetime(2026, 1, 18, 5, 0, tzinfo=timezone.utc),
            datetime(2026, 1, 18, 18, 0, tzinfo=timezone.utc),
        )
        == []
    )
    # Sunday reopen follows America/New_York DST: 18:00 ET in Jan (EST = 23:00 UTC)
    jan_reopen = trading_session_windows(
        "cme_futures",
        datetime(2026, 1, 18, 22, 0, tzinfo=timezone.utc),
        datetime(2026, 1, 18, 23, 30, tzinfo=timezone.utc),
    )
    assert len(jan_reopen) == 1
    assert abs(jan_reopen[0][2] - 30.0) < 1e-6

    # HKEX half-day (2026-12-24 09:30-12:00 HKT = 01:30-04:00 UTC) has 150 active minutes, no lunch subtraction
    hk_half = trading_session_windows(
        "hkex",
        datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 24, 5, 0, tzinfo=timezone.utc),
    )
    assert len(hk_half) == 1
    assert abs(hk_half[0][2] - 150.0) < 1e-6






