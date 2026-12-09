import { expect, test, type Page } from "@playwright/test";

function buildMockMarketRoutes(page: Page) {
  const instruments = [
    {
      instrument_id: "jio_platforms_nse",
      symbol: "JPL.NS",
      display_name: "Jio Platforms",
      instrument_type: "equity",
      group: "telecom_peers",
      exchange: "NSE",
      provider_exchange_code: "NSI",
      currency: "INR",
      exchange_timezone: "Asia/Kolkata",
      trading_calendar: "nse",
      industry: "telecom",
      related_company_id: "jio",
      provider_support_status: "verified_active",
      supported_intervals: ["1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo"],
      supports_streaming: true,
      default_watchlist: true,
      data_source: "yahoo_finance",
      aliases: ["jio", "jpl"],
      notes: null,
      in_watchlist: true,
      session: { state: "closed_after_hours", is_open: false, as_of_exchange_time: "2026-12-08T02:00:00+05:30", reason: "Outside regular session." },
      stored_bar_counts: { "1d": 60, "5m": 60 },
      latest_price: 1402.1,
      latest_change_pct: 1.24,
      freshness_state: "market_closed",
      fundamental_coverage_available: true,
    },
    {
      instrument_id: "bharti_airtel_nse",
      symbol: "BHARTIARTL.NS",
      display_name: "Bharti Airtel",
      instrument_type: "equity",
      group: "telecom_peers",
      exchange: "NSE",
      provider_exchange_code: "NSI",
      currency: "INR",
      exchange_timezone: "Asia/Kolkata",
      trading_calendar: "nse",
      industry: "telecom",
      related_company_id: "airtel",
      provider_support_status: "verified_active",
      supported_intervals: ["1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo"],
      supports_streaming: true,
      default_watchlist: true,
      data_source: "yahoo_finance",
      aliases: ["airtel", "bharti"],
      notes: null,
      in_watchlist: true,
      session: { state: "closed_after_hours", is_open: false, as_of_exchange_time: "2026-12-08T02:00:00+05:30", reason: "Outside regular session." },
      stored_bar_counts: { "1d": 60, "5m": 60 },
      latest_price: 2055.0,
      latest_change_pct: 0.29,
      freshness_state: "market_closed",
      fundamental_coverage_available: true,
    },
    {
      instrument_id: "sbi_nse",
      symbol: "SBIN.NS",
      display_name: "State Bank of India",
      instrument_type: "equity",
      group: "banking_peers",
      exchange: "NSE",
      provider_exchange_code: "NSI",
      currency: "INR",
      exchange_timezone: "Asia/Kolkata",
      trading_calendar: "nse",
      industry: "banking",
      related_company_id: null,
      provider_support_status: "verified_active",
      supported_intervals: ["1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo"],
      supports_streaming: true,
      default_watchlist: true,
      data_source: "yahoo_finance",
      aliases: ["sbi"],
      notes: null,
      in_watchlist: true,
      session: { state: "closed_after_hours", is_open: false, as_of_exchange_time: "2026-12-08T02:00:00+05:30", reason: "Outside regular session." },
      stored_bar_counts: { "1d": 60 },
      latest_price: 1129.8,
      latest_change_pct: -0.45,
      freshness_state: "market_closed",
      fundamental_coverage_available: false,
    },
    {
      instrument_id: "nifty_50",
      symbol: "^NSEI",
      display_name: "Nifty 50",
      instrument_type: "index",
      group: "indian_indices",
      exchange: "NSE",
      provider_exchange_code: "NSI",
      currency: "INR",
      exchange_timezone: "Asia/Kolkata",
      trading_calendar: "nse",
      industry: null,
      related_company_id: null,
      provider_support_status: "verified_active",
      supported_intervals: ["1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo"],
      supports_streaming: false,
      default_watchlist: true,
      data_source: "yahoo_finance",
      aliases: ["nifty"],
      notes: null,
      in_watchlist: true,
      session: { state: "closed_after_hours", is_open: false, as_of_exchange_time: "2026-12-08T02:00:00+05:30", reason: "Outside regular session." },
      stored_bar_counts: { "1d": 60 },
      latest_price: 25921.2,
      latest_change_pct: 0.41,
      freshness_state: "market_closed",
      fundamental_coverage_available: false,
    },
  ];

  const baseCandles = Array.from({ length: 45 }, (_, idx) => {
    const day = String((idx % 28) + 1).padStart(2, "0");
    const month = idx < 28 ? "10" : "11";
    const px = 1350 + idx * 1.4;
    return {
      instrument_id: "jio_platforms_nse",
      symbol: "JPL.NS",
      interval: "1d",
      timestamp_utc: `2026-${month}-${day}T03:45:00Z`,
      timestamp_exchange: `2026-${month}-${day}T09:15:00+05:30`,
      open: px - 2,
      high: px + 6,
      low: px - 5,
      close: px + 1,
      adj_close: px + 1,
      volume: 1_200_000 + idx * 10_000,
      dividends: 0,
      stock_splits: 0,
      is_provisional: false,
      is_finalized: true,
      adjustment_policy: "raw_unadjusted",
      data_source: "yahoo_finance",
      acquired_at_utc: "2026-12-07T19:00:00Z",
      tick_count: 0,
    };
  });

  const seriesPoints = baseCandles.map((c, idx) => ({
    timestamp_utc: c.timestamp_utc,
    timestamp_exchange: c.timestamp_exchange,
    close: c.close,
    sma_20: idx >= 19 ? c.close - 4 : null,
    sma_50: null,
    sma_200: null,
    ema_12: idx >= 11 ? c.close - 2 : null,
    ema_26: idx >= 25 ? c.close - 5 : null,
    ema_50: null,
    rsi_14: idx >= 14 ? 58.4 : null,
    macd_line: idx >= 25 ? 3.2 : null,
    macd_signal: idx >= 33 ? 2.5 : null,
    macd_histogram: idx >= 33 ? 0.7 : null,
    roc_10_pct: 1.5,
    bb_upper: idx >= 19 ? c.close + 15 : null,
    bb_middle: idx >= 19 ? c.close - 4 : null,
    bb_lower: idx >= 19 ? c.close - 23 : null,
    atr_14: idx >= 14 ? 14.2 : null,
    candle_vwap_approx: c.close - 1,
  }));

  return async () => {
    let savedWatchlist = ["JPL.NS", "BHARTIARTL.NS", "SBIN.NS", "^NSEI"];

    await page.route("**/api/v1/system/capabilities*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          deployment_mode: "local",
          deployment_policy: "owner_full_data",
          environment: "development",
          local_market_enabled: true,
          local_corporate_enabled: true,
          local_regulatory_enabled: true,
          local_ops_enabled: true,
          byok_supported: true,
          llm_provider: "disabled",
          llm_enabled: false,
          rag_retrieval_mode: "bm25_only",
        }),
      }),
    );

    await page.route("**/api/v1/local/market/instruments*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: instruments.length,
          watchlist_symbols: savedWatchlist,
          source_policy: { name: "yahoo_finance_local_market" },
          items: instruments,
        }),
      }),
    );

    await page.route("**/api/v1/local/market/overview*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          generated_at_utc: "2026-12-07T19:00:00Z",
          instrument_count: instruments.length,
          watchlist_symbols: savedWatchlist,
          rate_limited: false,
          errors: {},
          stream_status: { state: "closed_session", subscribed_count: 0, buffered_ticks: 0 },
          items: instruments.map((inst) => ({
            instrument: inst,
            quote: {
              instrument_id: inst.instrument_id,
              symbol: inst.symbol,
              display_name: inst.display_name,
              instrument_type: inst.instrument_type,
              group: inst.group,
              exchange: inst.exchange,
              currency: inst.currency,
              exchange_timezone: inst.exchange_timezone,
              session_state: "closed_after_hours",
              price: inst.latest_price,
              previous_close: inst.latest_price - 5,
              change_pct: inst.latest_change_pct,
              volume: inst.symbol.startsWith("^") ? 0 : 1_850_000,
              average_volume: 1_500_000,
              market_cap: inst.symbol.startsWith("^") ? null : 1_200_000_000_000,
              fifty_two_week_low: inst.latest_price * 0.8,
              fifty_two_week_high: inst.latest_price * 1.15,
              trailing_pe: inst.symbol.startsWith("^") ? null : 32.5,
              market_time_utc: "2026-12-07T10:00:00Z",
              acquired_at_utc: "2026-12-07T19:00:00Z",
              freshness_state: "market_closed",
              price_source: "yahoo_quote",
              provider_status: "cached",
            },
            return_1w_pct: 1.4,
            return_1m_pct: 4.2,
            volatility_20d_ann_pct: 18.7,
            daily_bars_cached: 60,
          })),
          fundamental_separation_note: "Market data separate from 914 audited observations.",
        }),
      }),
    );

    await page.route("**/api/v1/local/market/candles*", (route) => {
      const url = new URL(route.request().url());
      const symbol = url.searchParams.get("symbol") ?? "JPL.NS";
      const interval = url.searchParams.get("interval") ?? "1d";
      const start = url.searchParams.get("start");
      const end = url.searchParams.get("end");
      const filtered = baseCandles.filter((c) => {
        const d = c.timestamp_exchange.slice(0, 10);
        if (start && d < start) return false;
        if (end && d > end) return false;
        return true;
      });
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          instrument: { symbol, display_name: symbol },
          interval,
          adjustment_policy: url.searchParams.get("adjustment_policy") ?? "raw_unadjusted",
          status: "cached",
          bar_count: filtered.length,
          provisional_included: false,
          candles: filtered.map((c) => ({ ...c, symbol, interval })),
          warning: null,
        }),
      });
    });

    await page.route("**/api/v1/local/market/indicators*", (route) => {
      const url = new URL(route.request().url());
      const symbol = url.searchParams.get("symbol") ?? "JPL.NS";
      const interval = url.searchParams.get("interval") ?? "1d";
      const start = url.searchParams.get("start");
      const end = url.searchParams.get("end");
      const filteredSeries = seriesPoints.filter((pt) => {
        const d = pt.timestamp_exchange.slice(0, 10);
        if (start && d < start) return false;
        if (end && d > end) return false;
        return true;
      });
      const lastPt = filteredSeries[filteredSeries.length - 1];
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          symbol,
          instrument_id: symbol.toLowerCase(),
          display_name: symbol,
          currency: "INR",
          interval,
          adjustment_policy: "raw_unadjusted",
          status: filteredSeries.length >= 2 ? "ok" : "insufficient_data",
          bar_count: filteredSeries.length,
          start_timestamp: filteredSeries[0]?.timestamp_exchange ?? null,
          end_timestamp: lastPt?.timestamp_exchange ?? null,
          returns: {
            "1w": { horizon: "1w", return_pct: 1.4, status: "ok" },
            "1m": { horizon: "1m", return_pct: 4.2, status: "ok" },
          },
          latest_indicators: {
            close: lastPt?.close ?? 1412.6,
            sma_20: lastPt?.sma_20 ?? 1408.0,
            sma_50: null,
            sma_200: null,
            ema_12: 1410.1,
            ema_26: 1406.0,
            ema_50: null,
            rsi_14: 58.4,
            macd_line: 3.2,
            macd_signal: 2.5,
            macd_histogram: 0.7,
            roc_10_pct: 1.5,
            bb_upper: 1427.6,
            bb_middle: 1408.0,
            bb_lower: 1388.4,
            bb_bandwidth_pct: 2.78,
            bb_percent_b: 0.62,
            atr_14: 14.2,
          },
          series: filteredSeries,
          volatility: {
            realized_volatility_20_ann_pct: 18.7,
            max_drawdown_pct: -3.2,
          },
          volume_analytics: {
            has_positive_volume: true,
            candle_vwap_approx: 1411.1,
          },
          formulas: { rsi_14: "Wilder 14" },
          warnings: [],
          disclaimer:
            "Market analytics are descriptive mathematical transformations of historical prices and volumes with explicit lookback windows. They do not constitute investment advice or buy/sell signals.",
        }),
      });
    });

    await page.route("**/api/v1/local/market/compare*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          interval: "1d",
          adjustment_policy: "raw_unadjusted",
          alignment_mode: "exchange_calendar_date",
          benchmark_symbol: "^NSEI",
          base_value: 100,
          corr_window: 30,
          status: "ok",
          overlapping_points: 30,
          currencies: ["INR"],
          assets: [
            {
              symbol: "BHARTIARTL.NS",
              instrument_id: "bharti_airtel_nse",
              display_name: "Bharti Airtel",
              currency: "INR",
              overlapping_bars: 30,
              period_return_pct: 5.2,
              excess_return_vs_benchmark_pct: 2.1,
              annualized_volatility_pct: 19.4,
              max_drawdown_pct: -2.8,
              beta_vs_benchmark: 0.91,
              correlation_vs_benchmark: 0.72,
            },
            {
              symbol: "JPL.NS",
              instrument_id: "jio_platforms_nse",
              display_name: "Jio Platforms",
              currency: "INR",
              overlapping_bars: 30,
              period_return_pct: 4.2,
              excess_return_vs_benchmark_pct: 1.1,
              annualized_volatility_pct: 18.7,
              max_drawdown_pct: -3.2,
              beta_vs_benchmark: 0.85,
              correlation_vs_benchmark: 0.68,
            },
          ],
          correlation_matrix: [
            { symbol_a: "BHARTIARTL.NS", symbol_b: "BHARTIARTL.NS", correlation: 1, overlapping_returns: 29 },
            { symbol_a: "BHARTIARTL.NS", symbol_b: "JPL.NS", correlation: 0.65, overlapping_returns: 29 },
            { symbol_a: "JPL.NS", symbol_b: "BHARTIARTL.NS", correlation: 0.65, overlapping_returns: 29 },
            { symbol_a: "JPL.NS", symbol_b: "JPL.NS", correlation: 1, overlapping_returns: 29 },
          ],
          normalized_series: [
            { aligned_key: "2026-10-15", values: { "BHARTIARTL.NS": 100, "JPL.NS": 100 }, rolling_correlation: {} },
            { aligned_key: "2026-11-15", values: { "BHARTIARTL.NS": 105.2, "JPL.NS": 104.2 }, rolling_correlation: {} },
          ],
          warnings: [],
          formulas: {},
          disclaimer:
            "Market analytics are descriptive mathematical transformations of historical prices and volumes with explicit lookback windows. They do not constitute investment advice or buy/sell signals.",
        }),
      }),
    );

    await page.route("**/api/v1/local/market/status*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          read_only: false,
          storage_ready: true,
          db_name: "market_intelligence.duckdb",
          db_size_bytes: 524288,
          counts: { instruments: 41, quotes: 41, ticks: 21, candles: 1200, provisional_candles: 0, quality_events: 2, acquisition_runs: 3 },
          registry_instrument_count: 41,
          watchlist_symbols: savedWatchlist,
          rate_limit_active: false,
          last_error: null,
          stream: { state: "closed_session", subscribed_count: 0, buffered_ticks: 0 },
          coverage: [],
          recent_runs: [],
        }),
      }),
    );

    await page.route("**/api/v1/local/market/quality*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: 1,
          by_severity: { WARNING: 1 },
          by_event_type: { stale_open_session_quote: 1 },
          events: [
            {
              event_id: "mqe_demo",
              symbol: "JPL.NS",
              interval: "5m",
              event_type: "missing_intraday_bars",
              severity: "INFO",
              message: "Verified sample market data quality event.",
            },
          ],
        }),
      }),
    );

    await page.route("**/api/v1/local/market/watchlist*", async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { symbols?: string[] };
        savedWatchlist = body.symbols ?? savedWatchlist;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ watchlist_id: "default", symbols: savedWatchlist }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ watchlist_id: "default", symbols: savedWatchlist }),
      });
    });
  };
}

test.describe("Local Market Intelligence Workspace (/markets)", () => {
  test("renders overview, watchlist search, detail charts, comparison, and diagnostics without console errors", async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    });

    await buildMockMarketRoutes(page)();
    await page.goto("/markets");

    await expect(page.getByRole("heading", { name: "Market Intelligence Watch" })).toBeVisible();
    await expect(page.getByText("Separate from 914 Audited Filings")).toBeVisible();
    await expect(page.getByRole("button", { name: /Jio Platforms/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /State Bank of India/i })).toBeVisible();

    // Watchlist tab & search
    await page.getByRole("tab", { name: "Watchlist & Search" }).click();
    await page.getByPlaceholder(/Search symbol/i).fill("SBI");
    await expect(page.getByRole("cell", { name: "SBIN.NS", exact: true })).toBeVisible();
    await expect(page.getByText("Market Prices Only")).toBeVisible();

    // Instrument Detail tab + date controls + ECharts canvas render
    await page.getByRole("tab", { name: "Instrument Detail" }).click();
    await expect(page.getByText("Provider-Reported Quote Metrics")).toBeVisible();
    await expect(page.getByText("Quantour-Calculated Returns & Technicals")).toBeVisible();
    await expect(page.getByLabel("Start Date")).toBeVisible();
    await expect(page.getByLabel("End Date")).toBeVisible();
    const dateRangeCandlesPromise = page.waitForRequest(
      (req) =>
        req.url().includes("/api/v1/local/market/candles") &&
        req.url().includes("start=2026-11-01") &&
        req.url().includes("end=2026-11-30"),
    );
    const dateRangeIndicatorsPromise = page.waitForRequest(
      (req) =>
        req.url().includes("/api/v1/local/market/indicators") &&
        req.url().includes("start=2026-11-01") &&
        req.url().includes("end=2026-11-30"),
    );
    await page.getByLabel("Start Date").fill("2026-11-01");
    await page.getByLabel("End Date").fill("2026-11-30");
    await Promise.all([dateRangeCandlesPromise, dateRangeIndicatorsPromise]);
    await page.getByRole("button", { name: "Clear Dates" }).click();
    await expect(page.locator("canvas").first()).toBeVisible();
    await page.getByRole("button", { name: "MACD" }).click();

    // Compare & Correlation tab + heatmap canvas
    await page.getByRole("tab", { name: "Compare & Correlation" }).click();
    await expect(page.getByText("Cross-Instrument Performance & Correlation Analysis")).toBeVisible();
    await expect(page.locator("canvas").first()).toBeVisible();

    // Diagnostics & Quality tab
    await page.getByRole("tab", { name: "Diagnostics & Quality" }).click();
    await expect(page.getByText("market_intelligence.duckdb")).toBeVisible();
    await expect(page.getByText("Verified sample market data quality event.")).toBeVisible();

    expect(errors).toEqual([]);
  });
});
