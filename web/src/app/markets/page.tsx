"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart2,
  Database,
  RefreshCw,
  Search,
  Star,
} from "lucide-react";
import {
  ComparisonCharts,
  MarketDetailCharts,
} from "@/components/markets/MarketCharts";
import {
  extractQuoteChangePct,
  formatCompactNumber,
  formatExchangeTimestamp,
  formatFreshnessLabel,
  formatMarketNumber,
  formatSignedPct,
  freshnessBadgeTone,
} from "@/components/markets/formatters";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/tabs";
import {
  type AdjustmentPolicy,
  controlMarketStream,
  fetchMarketCandles,
  fetchMarketComparison,
  fetchMarketIndicators,
  fetchMarketInstruments,
  fetchMarketOverview,
  fetchMarketQuality,
  fetchMarketStatus,
  MARKET_GROUP_LABELS,
  MARKET_INTERVAL_OPTIONS,
  type MarketCandlesResponse,
  type MarketCompareResponse,
  type MarketIndicatorsResponse,
  type MarketInstrumentItemModel,
  type MarketInterval,
  type MarketOverviewResponse,
  type MarketQualityResponse,
  type MarketStatusResponse,
  refreshMarketData,
  updateMarketWatchlist,
  useLocalMarketBrowser,
} from "@/lib/localMarket";
import {
  type CorporateMarketReactionsResponse,
  fetchCorporateMarketReactions,
} from "@/lib/corporate";

type WorkspaceTab = "overview" | "watchlist" | "detail" | "compare" | "diagnostics";

const GROUP_ORDER = [
  "indian_indices",
  "telecom_peers",
  "banking_core",
  "banking_peers",
  "global_benchmarks",
  "fx",
  "commodities",
] as const;

export default function MarketsPage() {
  const localBrowser = useLocalMarketBrowser();
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("overview");
  const [offlineMode, setOfflineMode] = useState<boolean>(false);
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Overview & Watchlist state
  const [instruments, setInstruments] = useState<MarketInstrumentItemModel[]>([]);
  const [watchlistSymbols, setWatchlistSymbols] = useState<string[]>([]);
  const [overview, setOverview] = useState<MarketOverviewResponse | null>(null);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [groupFilter, setGroupFilter] = useState<string>("all");

  // Detail workspace state
  const [selectedSymbol, setSelectedSymbol] = useState<string>("JPL.NS");
  const [interval, setIntervalValue] = useState<MarketInterval>("1d");
  const [limit, setLimit] = useState<number>(360);
  const [startDate, setStartDate] = useState<string>("");
  const [endDate, setEndDate] = useState<string>("");
  const [adjustmentPolicy, setAdjustmentPolicy] =
    useState<AdjustmentPolicy>("raw_unadjusted");
  const [candlesData, setCandlesData] = useState<MarketCandlesResponse | null>(null);
  const [indicatorsData, setIndicatorsData] =
    useState<MarketIndicatorsResponse | null>(null);
  const [eventMarkersData, setEventMarkersData] =
    useState<CorporateMarketReactionsResponse | null>(null);
  const [showEventMarkers, setShowEventMarkers] = useState<boolean>(true);
  const [oscillator, setOscillator] = useState<"rsi" | "macd">("rsi");
  const [overlays, setOverlays] = useState({
    sma20: true,
    sma50: true,
    bollinger: false,
    vwap: false,
  });

  // Comparison workspace state
  const [compareSymbols, setCompareSymbols] = useState<string[]>([
    "BHARTIARTL.NS",
    "JPL.NS",
    "HDFCBANK.NS",
    "SBIN.NS",
  ]);
  const [benchmarkSymbol, setBenchmarkSymbol] = useState<string>("^NSEI");
  const [compareInterval, setCompareInterval] = useState<MarketInterval>("1d");
  const [compareData, setCompareData] = useState<MarketCompareResponse | null>(null);

  // Diagnostics & Quality state
  const [statusData, setStatusData] = useState<MarketStatusResponse | null>(null);
  const [qualityData, setQualityData] = useState<MarketQualityResponse | null>(null);
  const [severityFilter, setSeverityFilter] = useState<string>("all");

  const loadCore = useCallback(
    async (forceRefresh = false, signal?: AbortSignal) => {
      try {
        const [instRes, ovRes] = await Promise.all([
          fetchMarketInstruments(undefined, signal),
          fetchMarketOverview({ refresh: forceRefresh, offline: offlineMode }, signal),
        ]);
        if (signal?.aborted) return;
        setInstruments(instRes.items);
        setWatchlistSymbols(instRes.watchlist_symbols);
        setOverview(ovRes);
        setErrorBanner(null);
      } catch (err) {
        if (signal?.aborted) return;
        setErrorBanner(err instanceof Error ? err.message : "Failed to load market overview.");
      }
    },
    [offlineMode],
  );

  const loadDetail = useCallback(
    async (forceRefresh = false, signal?: AbortSignal) => {
      if (startDate && endDate && startDate > endDate) {
        setErrorBanner("Start Date must not be after End Date.");
        return;
      }
      try {
        const effectiveLimit = startDate || endDate ? Math.max(limit, 5000) : limit;
        const [cRes, iRes] = await Promise.all([
          fetchMarketCandles(
            {
              symbol: selectedSymbol,
              interval,
              start: startDate || undefined,
              end: endDate || undefined,
              limit: effectiveLimit,
              adjustment_policy: adjustmentPolicy,
              include_provisional: true,
              refresh: forceRefresh,
              offline: offlineMode,
            },
            signal,
          ),
          fetchMarketIndicators(
            {
              symbol: selectedSymbol,
              interval,
              start: startDate || undefined,
              end: endDate || undefined,
              limit: effectiveLimit,
              adjustment_policy: adjustmentPolicy,
              include_series: true,
              refresh: false,
              offline: offlineMode,
            },
            signal,
          ),
        ]);
        if (signal?.aborted) return;
        setCandlesData(cRes);
        setIndicatorsData(iRes);
        const corpMap: Record<string, string> = {
          "HDFCBANK.NS": "hdfc",
          "ICICIBANK.NS": "icici",
          "AXISBANK.NS": "axis",
          "BHARTIARTL.NS": "airtel",
          "RELIANCE.NS": "reliance",
          "IDEA.NS": "vi",
          "JPL.NS": "jio",
        };
        const corpKey = corpMap[selectedSymbol];
        if (corpKey) {
          fetchCorporateMarketReactions(corpKey, { limit: 8 })
            .then((rx) => {
              if (!signal?.aborted) setEventMarkersData(rx);
            })
            .catch(() => {});
        } else {
          setEventMarkersData(null);
        }
        setErrorBanner(null);
      } catch (err) {
        if (signal?.aborted) return;
        setErrorBanner(err instanceof Error ? err.message : "Failed to load instrument detail.");
      }
    },
    [adjustmentPolicy, endDate, interval, limit, offlineMode, selectedSymbol, startDate],
  );

  const loadCompare = useCallback(
    async (signal?: AbortSignal) => {
      if (compareSymbols.length < 2) {
        setCompareData(null);
        return;
      }
      try {
        const cmpRes = await fetchMarketComparison(
          {
            symbols: compareSymbols.join(","),
            benchmark: benchmarkSymbol,
            interval: compareInterval,
            corr_window: 30,
            adjustment_policy: adjustmentPolicy,
            limit: 360,
            refresh: false,
            offline: offlineMode,
          },
          signal,
        );
        if (signal?.aborted) return;
        setCompareData(cmpRes);
      } catch (err) {
        if (signal?.aborted) return;
        setErrorBanner(err instanceof Error ? err.message : "Failed to compare instruments.");
      }
    },
    [adjustmentPolicy, benchmarkSymbol, compareInterval, compareSymbols, offlineMode],
  );

  const loadDiagnostics = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const [stRes, qRes] = await Promise.all([
          fetchMarketStatus(signal),
          fetchMarketQuality(
            { severity: severityFilter === "all" ? undefined : severityFilter, limit: 100 },
            signal,
          ),
        ]);
        if (signal?.aborted) return;
        setStatusData(stRes);
        setQualityData(qRes);
      } catch (err) {
        if (signal?.aborted) return;
        setErrorBanner(err instanceof Error ? err.message : "Failed to load market diagnostics.");
      }
    },
    [severityFilter],
  );

  useEffect(() => {
    if (!localBrowser) return;
    const ctrl = new AbortController();
    void loadCore(false, ctrl.signal);
    void loadDetail(false, ctrl.signal);
    return () => ctrl.abort();
  }, [localBrowser, loadCore, loadDetail]);

  useEffect(() => {
    if (!localBrowser || activeTab !== "compare") return;
    const ctrl = new AbortController();
    void loadCompare(ctrl.signal);
    return () => ctrl.abort();
  }, [activeTab, localBrowser, loadCompare]);

  useEffect(() => {
    if (!localBrowser || activeTab !== "diagnostics") return;
    const ctrl = new AbortController();
    void loadDiagnostics(ctrl.signal);
    return () => ctrl.abort();
  }, [activeTab, localBrowser, loadDiagnostics]);

  useEffect(() => {
    if (!localBrowser || !autoRefresh || offlineMode) return;
    const timer = window.setInterval(() => {
      void loadCore(false);
      if (activeTab === "detail") void loadDetail(false);
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [activeTab, autoRefresh, loadCore, loadDetail, localBrowser, offlineMode]);

  const overviewBySymbol = useMemo(() => {
    const map = new Map<string, MarketOverviewResponse["items"][number]>();
    for (const item of overview?.items ?? []) {
      map.set(item.quote.symbol, item);
    }
    return map;
  }, [overview]);

  const selectedOverview = overviewBySymbol.get(selectedSymbol);

  const filteredWatchlistRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return instruments.filter((inst) => {
      if (groupFilter !== "all" && inst.group !== groupFilter) return false;
      if (!q) return true;
      return (
        inst.symbol.toLowerCase().includes(q) ||
        inst.display_name.toLowerCase().includes(q) ||
        inst.exchange.toLowerCase().includes(q) ||
        (inst.aliases ?? []).some((a) => a.toLowerCase().includes(q))
      );
    });
  }, [groupFilter, instruments, searchQuery]);

  async function handleManualRefresh() {
    setBusyAction("refresh");
    try {
      await refreshMarketData({
        symbols: null,
        force: true,
        offline: offlineMode,
        include_history: false,
      });
      await loadCore(false);
      await loadDetail(true);
      if (activeTab === "diagnostics") await loadDiagnostics();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Refresh failed.");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleBackfill() {
    setBusyAction("backfill");
    try {
      await refreshMarketData({
        symbols: null,
        force: true,
        offline: false,
        include_history: true,
        intervals: ["1d", "1wk", "1mo", "1h", "30m", "15m", "5m", "2m", "1m"],
        incremental: true,
      });
      await loadCore(false);
      await loadDetail(false);
      await loadDiagnostics();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Backfill failed.");
    } finally {
      setBusyAction(null);
    }
  }

  function applyDatePreset(preset: "1m" | "3m" | "1y" | "5y" | "clear") {
    if (preset === "clear") {
      setStartDate("");
      setEndDate("");
      return;
    }
    const now = new Date();
    const endStr = now.toISOString().slice(0, 10);
    const start = new Date(now);
    if (preset === "1m") start.setMonth(start.getMonth() - 1);
    else if (preset === "3m") start.setMonth(start.getMonth() - 3);
    else if (preset === "1y") start.setFullYear(start.getFullYear() - 1);
    else if (preset === "5y") start.setFullYear(start.getFullYear() - 5);
    setStartDate(start.toISOString().slice(0, 10));
    setEndDate(endStr);
  }

  async function handleToggleWatchlist(symbol: string) {
    const exists = watchlistSymbols.includes(symbol);
    const next = exists
      ? watchlistSymbols.filter((s) => s !== symbol)
      : [...watchlistSymbols, symbol];
    if (next.length === 0) return;
    try {
      const saved = await updateMarketWatchlist(next);
      setWatchlistSymbols(saved.symbols);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Could not update watchlist.");
    }
  }

  async function handleToggleStream(action: "start" | "stop") {
    setBusyAction("stream");
    try {
      await controlMarketStream({ action, force_even_if_closed: false });
      await loadDiagnostics();
      await loadCore(false);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Stream action failed.");
    } finally {
      setBusyAction(null);
    }
  }

  function openInstrumentDetail(symbol: string) {
    setSelectedSymbol(symbol);
    setActiveTab("detail");
  }

  if (!localBrowser) {
    return (
      <div className="space-y-4">
        <header>
          <h1 className="text-[22px] font-semibold tracking-tight text-[#0F172A]">
            Local Market Intelligence
          </h1>
          <p className="text-sm text-[#475569]">
            Personal Yahoo Finance quotes, multi-interval OHLCV history, and technical analytics are restricted to local loopback deployments.
          </p>
        </header>
        <Card className="border-[#E2E8F0] shadow-xs">
          <CardContent className="pt-6 text-sm text-[#475569]">
            Start Quantour locally with <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">QUANTOUR_LOCAL_MARKET_ENABLED=1</code> and open via <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">http://localhost:3000/markets</code>.
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-semibold tracking-tight text-[#0F172A]">
              Market Intelligence Watch
            </h1>
            <Badge variant="outline" className="border-blue-200 bg-blue-50 text-blue-700">
              Local Loopback Mode
            </Badge>
            <Badge variant="outline" className="border-slate-200 bg-slate-50 text-slate-700">
              Separate from 914 Audited Filings
            </Badge>
          </div>
          <p className="mt-1 text-sm text-[#475569]">
            {overview?.instrument_count ?? instruments.length} verified instruments across NSE equities, sector peers, Indian/global indices, FX, and commodities backed by isolated local storage.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant={offlineMode ? "default" : "outline"}
            size="sm"
            onClick={() => setOfflineMode((v) => !v)}
          >
            {offlineMode ? "Offline Cache Only" : "Live + Cache"}
          </Button>
          <Button
            type="button"
            variant={autoRefresh && !offlineMode ? "outline" : "ghost"}
            size="sm"
            onClick={() => setAutoRefresh((v) => !v)}
          >
            Auto-15s: {autoRefresh && !offlineMode ? "ON" : "OFF"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busyAction !== null || offlineMode}
            onClick={handleBackfill}
          >
            <Database className="size-3.5" />
            {busyAction === "backfill" ? "Backfilling..." : "Backfill Watchlist"}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={busyAction !== null}
            onClick={handleManualRefresh}
          >
            <RefreshCw className={`size-3.5 ${busyAction === "refresh" ? "animate-spin" : ""}`} />
            {busyAction === "refresh" ? "Refreshing..." : "Refresh"}
          </Button>
        </div>
      </header>

      {errorBanner && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-sm text-amber-900"
        >
          <AlertTriangle className="size-4 shrink-0" />
          <span>{errorBanner}</span>
        </div>
      )}

      <Tabs
        value={activeTab}
        onValueChange={(val) => setActiveTab(val as WorkspaceTab)}
      >
        <TabsList className="flex-wrap">
          <TabsTrigger value="overview">Market Overview</TabsTrigger>
          <TabsTrigger value="watchlist">Watchlist & Search</TabsTrigger>
          <TabsTrigger value="detail">Instrument Detail</TabsTrigger>
          <TabsTrigger value="compare">Compare & Correlation</TabsTrigger>
          <TabsTrigger value="diagnostics">Diagnostics & Quality</TabsTrigger>
        </TabsList>

        {/* 1. OVERVIEW TAB */}
        <TabsContent value="overview" className="space-y-6">
          {GROUP_ORDER.map((groupKey) => {
            const groupItems = (overview?.items ?? []).filter(
              (item) => String(item.instrument.group) === groupKey,
            );
            if (groupItems.length === 0) return null;
            return (
              <section key={groupKey} className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold tracking-tight text-[#0F172A]">
                    {MARKET_GROUP_LABELS[groupKey] ?? groupKey}
                  </h2>
                  <span className="text-xs text-[#64748B]">
                    {groupItems.length} instruments
                  </span>
                </div>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {groupItems.map((row) => {
                    const q = row.quote;
                    const chgPct = extractQuoteChangePct(q);
                    const isPos = chgPct !== null && chgPct > 0;
                    const isNeg = chgPct !== null && chgPct < 0;
                    const hasAudited = Boolean(row.instrument.related_company_id);
                    return (
                      <button
                        key={q.symbol}
                        type="button"
                        onClick={() => openInstrumentDetail(q.symbol)}
                        className="rounded-lg border border-[#E2E8F0] bg-white p-3.5 text-left shadow-2xs transition-colors hover:border-[#1D4ED8]/50 hover:bg-slate-50/50"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="text-xs font-semibold text-[#0F172A]">
                              {q.display_name}
                            </div>
                            <div className="font-mono text-[11px] text-[#64748B]">
                              {q.symbol} · {q.exchange}
                            </div>
                          </div>
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${freshnessBadgeTone(q.freshness_state)}`}
                          >
                            {formatFreshnessLabel(q.freshness_state)}
                          </span>
                        </div>
                        <div className="mt-3 flex items-baseline justify-between gap-2">
                          <div className="font-mono text-lg font-semibold tabular-nums text-[#0F172A]">
                            {q.price !== null && q.price !== undefined
                              ? `${formatMarketNumber(q.price)} ${q.currency ?? ""}`
                              : "—"}
                          </div>
                          <div
                            className={`font-mono text-xs font-semibold tabular-nums ${
                              isPos
                                ? "text-emerald-700"
                                : isNeg
                                  ? "text-rose-700"
                                  : "text-[#64748B]"
                            }`}
                          >
                            {formatSignedPct(chgPct)}
                          </div>
                        </div>
                        <div className="mt-2 flex items-center justify-between text-[11px] text-[#64748B]">
                          <span>
                            1M: {formatSignedPct(row.return_1m_pct)} · Vol20:{" "}
                            {row.volatility_20d_ann_pct !== null &&
                            row.volatility_20d_ann_pct !== undefined
                              ? `${row.volatility_20d_ann_pct.toFixed(1)}%`
                              : "—"}
                          </span>
                          <span className="text-[10px]">
                            {hasAudited ? "Filings Linked" : "Market Only"}
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>
            );
          })}
        </TabsContent>

        {/* 2. WATCHLIST & SEARCH TAB */}
        <TabsContent value="watchlist" className="space-y-4">
          <Card className="border-[#E2E8F0]">
            <CardHeader className="pb-3">
              <CardTitle className="text-base">
                Local Market Universe & Customizable Watchlist
              </CardTitle>
              <CardDescription>
                Filter verified market tickers, monitor freshness/session states, and pin instruments to your local persistent watchlist ({watchlistSymbols.length} pinned).
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <div className="relative min-w-56 flex-1">
                  <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-[#64748B]" />
                  <Input
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search symbol, company, alias, or exchange..."
                    className="pl-8"
                  />
                </div>
                <Select value={groupFilter} onValueChange={setGroupFilter}>
                  <SelectTrigger className="w-52">
                    <SelectValue placeholder="Filter group" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All groups ({instruments.length})</SelectItem>
                    {GROUP_ORDER.map((g) => (
                      <SelectItem key={g} value={g}>
                        {MARKET_GROUP_LABELS[g] ?? g}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="overflow-x-auto rounded-md border border-[#E2E8F0]">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                    <tr className="border-b border-[#E2E8F0]">
                      <th className="px-3 py-2">Pin</th>
                      <th className="px-3 py-2">Symbol</th>
                      <th className="px-3 py-2">Instrument</th>
                      <th className="px-3 py-2">Exchange / Cur</th>
                      <th className="px-3 py-2 text-right">Last Price</th>
                      <th className="px-3 py-2 text-right">Chg %</th>
                      <th className="px-3 py-2 text-right">1M Return</th>
                      <th className="px-3 py-2">Session</th>
                      <th className="px-3 py-2">Freshness</th>
                      <th className="px-3 py-2">Filings Coverage</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E2E8F0]">
                    {filteredWatchlistRows.map((inst) => {
                      const ovItem = overviewBySymbol.get(inst.symbol);
                      const q = ovItem?.quote;
                      const chgPct = extractQuoteChangePct(q);
                      const pinned = watchlistSymbols.includes(inst.symbol);
                      return (
                        <tr
                          key={inst.symbol}
                          className="cursor-pointer hover:bg-slate-50"
                          onClick={() => openInstrumentDetail(inst.symbol)}
                        >
                          <td
                            className="px-3 py-2"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleToggleWatchlist(inst.symbol);
                            }}
                          >
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              aria-label={`Toggle ${inst.symbol} watchlist pin`}
                              className="h-7 w-7 p-0"
                            >
                              <Star
                                className={`size-3.5 ${
                                  pinned
                                    ? "fill-amber-400 text-amber-500"
                                    : "text-slate-300"
                                }`}
                              />
                            </Button>
                          </td>
                          <td className="px-3 py-2 font-mono font-semibold text-[#1D4ED8]">
                            {inst.symbol}
                          </td>
                          <td className="px-3 py-2 font-medium text-[#0F172A]">
                            {inst.display_name}
                          </td>
                          <td className="px-3 py-2 text-[#475569]">
                            {inst.exchange} · {inst.currency}
                          </td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">
                            {formatMarketNumber(q?.price ?? inst.latest_price)}
                          </td>
                          <td
                            className={`px-3 py-2 text-right font-mono tabular-nums ${
                              chgPct !== null && chgPct > 0
                                ? "text-emerald-700"
                                : chgPct !== null && chgPct < 0
                                  ? "text-rose-700"
                                  : "text-[#64748B]"
                            }`}
                          >
                            {formatSignedPct(chgPct)}
                          </td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">
                            {formatSignedPct(ovItem?.return_1m_pct)}
                          </td>
                          <td className="px-3 py-2 text-[#475569]">
                            {inst.session.state}
                          </td>
                          <td className="px-3 py-2">
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${freshnessBadgeTone(q?.freshness_state ?? inst.freshness_state)}`}
                            >
                              {formatFreshnessLabel(q?.freshness_state ?? inst.freshness_state)}
                            </span>
                          </td>
                          <td className="px-3 py-2 text-[11px] text-[#475569]">
                            {inst.fundamental_coverage_available
                              ? `Audited (${inst.related_company_id})`
                              : "Market Prices Only"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* 3. INSTRUMENT DETAIL TAB */}
        <TabsContent value="detail" className="space-y-4">
          <Card className="border-[#E2E8F0]">
            <CardContent className="flex flex-wrap items-center gap-3 pt-4">
              <div className="min-w-60 space-y-1">
                <label className="text-[11px] font-medium text-[#64748B]">
                  Instrument
                </label>
                <Select value={selectedSymbol} onValueChange={setSelectedSymbol}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {instruments.map((inst) => (
                      <SelectItem key={inst.symbol} value={inst.symbol}>
                        {inst.display_name} ({inst.symbol})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="w-40 space-y-1">
                <label className="text-[11px] font-medium text-[#64748B]">
                  Interval
                </label>
                <Select
                  value={interval}
                  onValueChange={(v) => setIntervalValue(v as MarketInterval)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {MARKET_INTERVAL_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="w-48 space-y-1">
                <label className="text-[11px] font-medium text-[#64748B]">
                  Price Adjustment Policy
                </label>
                <Select
                  value={adjustmentPolicy}
                  onValueChange={(v) => setAdjustmentPolicy(v as AdjustmentPolicy)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="raw_unadjusted">Raw Unadjusted Close</SelectItem>
                    <SelectItem value="dividend_split_adjusted">
                      Dividend & Split Adjusted
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="w-28 space-y-1">
                <label className="text-[11px] font-medium text-[#64748B]">
                  Window Bars
                </label>
                <Select
                  value={String(limit)}
                  onValueChange={(v) => setLimit(Number(v))}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="60">60</SelectItem>
                    <SelectItem value="180">180</SelectItem>
                    <SelectItem value="360">360</SelectItem>
                    <SelectItem value="1500">1500</SelectItem>
                    <SelectItem value="5000">5000</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="w-36 space-y-1">
                <label
                  htmlFor="market-start-date"
                  className="text-[11px] font-medium text-[#64748B]"
                >
                  Start Date
                </label>
                <Input
                  id="market-start-date"
                  aria-label="Start Date"
                  type="date"
                  value={startDate}
                  max={endDate || undefined}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="h-9 text-xs"
                />
              </div>

              <div className="w-36 space-y-1">
                <label
                  htmlFor="market-end-date"
                  className="text-[11px] font-medium text-[#64748B]"
                >
                  End Date
                </label>
                <Input
                  id="market-end-date"
                  aria-label="End Date"
                  type="date"
                  value={endDate}
                  min={startDate || undefined}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="h-9 text-xs"
                />
              </div>

              <div className="flex flex-wrap items-center gap-1 pt-4">
                {(["1m", "3m", "1y", "5y", "clear"] as const).map((preset) => (
                  <Button
                    key={preset}
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-8 px-2 text-[11px]"
                    onClick={() => applyDatePreset(preset)}
                  >
                    {preset === "clear" ? "Clear Dates" : preset.toUpperCase()}
                  </Button>
                ))}
              </div>

              <div className="ml-auto flex flex-wrap items-center gap-2 pt-4">
                {(
                  [
                    ["sma20", "SMA 20"],
                    ["sma50", "SMA 50"],
                    ["bollinger", "Bollinger"],
                    ["vwap", "Candle VWAP"],
                  ] as const
                ).map(([key, label]) => (
                  <Button
                    key={key}
                    type="button"
                    size="sm"
                    variant={overlays[key] ? "default" : "outline"}
                    onClick={() =>
                      setOverlays((prev) => ({ ...prev, [key]: !prev[key] }))
                    }
                  >
                    {label}
                  </Button>
                ))}
                <Button
                  type="button"
                  size="sm"
                  variant={oscillator === "rsi" ? "default" : "outline"}
                  onClick={() => setOscillator("rsi")}
                >
                  RSI (14)
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={oscillator === "macd" ? "default" : "outline"}
                  onClick={() => setOscillator("macd")}
                >
                  MACD
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card className="border-[#E2E8F0]">
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-lg">
                    <span>
                      {selectedOverview?.quote.display_name ?? selectedSymbol}
                    </span>
                    <span className="font-mono text-sm text-[#64748B]">
                      {selectedSymbol}
                    </span>
                  </CardTitle>
                  <CardDescription>
                    Exchange Timestamp:{" "}
                    {formatExchangeTimestamp(
                      selectedOverview?.quote.market_time_utc,
                      selectedOverview?.quote.exchange_timezone,
                    )}{" "}
                    · Acquired:{" "}
                    {formatExchangeTimestamp(
                      selectedOverview?.quote.acquired_at_utc,
                      "Asia/Kolkata",
                    )}
                    {candlesData?.provisional_included
                      ? " · Includes provisional streaming bar"
                      : ""}
                  </CardDescription>
                  {candlesData?.warning && (
                    <div className="mt-2 rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                      {candlesData.warning}
                    </div>
                  )}
                </div>
                <div className="text-right">
                  <div className="font-mono text-2xl font-bold tabular-nums text-[#0F172A]">
                    {selectedOverview?.quote.price !== null &&
                    selectedOverview?.quote.price !== undefined
                      ? `${formatMarketNumber(selectedOverview.quote.price)} ${selectedOverview.quote.currency ?? ""}`
                      : "—"}
                  </div>
                  <div className="mt-1 flex items-center justify-end gap-2">
                    <span className="font-mono text-xs font-semibold text-[#475569]">
                      {formatSignedPct(extractQuoteChangePct(selectedOverview?.quote))}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${freshnessBadgeTone(selectedOverview?.quote.freshness_state)}`}
                    >
                      {formatFreshnessLabel(selectedOverview?.quote.freshness_state)}
                    </span>
                  </div>
                </div>
              </div>
            </CardHeader>
            <CardContent>
              {candlesData && candlesData.candles.length > 0 ? (
                <MarketDetailCharts
                  symbol={selectedSymbol}
                  currency={selectedOverview?.quote.currency ?? "INR"}
                  candles={candlesData.candles}
                  indicators={indicatorsData}
                  overlays={overlays}
                  oscillator={oscillator}
                />
              ) : (
                <div className="rounded-md border border-dashed border-[#CBD5E1] py-12 text-center text-sm text-[#64748B]">
                  No candles stored at interval <code className="font-mono">{interval}</code>. Click Backfill or Refresh with Live mode enabled.
                </div>
              )}
            </CardContent>
          </Card>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Provider-Reported Quote Metrics</CardTitle>
                <CardDescription>Source: Yahoo Finance</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-2 gap-y-2 text-xs">
                <span className="text-[#64748B]">Previous Close</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.previous_close)}</span>
                <span className="text-[#64748B]">Day Range</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(selectedOverview?.quote.day_low)} – {formatMarketNumber(selectedOverview?.quote.day_high)}
                </span>
                <span className="text-[#64748B]">52-Week Range</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(selectedOverview?.quote.fifty_two_week_low)} – {formatMarketNumber(selectedOverview?.quote.fifty_two_week_high)}
                </span>
                <span className="text-[#64748B]">Volume / Avg Vol</span>
                <span className="text-right font-mono">
                  {formatCompactNumber(selectedOverview?.quote.volume)} / {formatCompactNumber(selectedOverview?.quote.average_volume)}
                </span>
                <span className="text-[#64748B]">Market Cap</span>
                <span className="text-right font-mono">{formatCompactNumber(selectedOverview?.quote.market_cap)}</span>
                <span className="text-[#64748B]">Bid / Ask</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(selectedOverview?.quote.bid)} / {formatMarketNumber(selectedOverview?.quote.ask)}
                </span>
              </CardContent>
            </Card>

            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Provider Market Valuation Metadata</CardTitle>
                <CardDescription>Optional Yahoo fields · Never merged into audited filings</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-2 gap-y-2 text-xs">
                <span className="text-[#64748B]">Trailing P/E</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.trailing_pe)}</span>
                <span className="text-[#64748B]">Forward P/E</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.forward_pe)}</span>
                <span className="text-[#64748B]">Price / Book</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.price_to_book)}</span>
                <span className="text-[#64748B]">Dividend Yield</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.dividend_yield)}</span>
                <span className="text-[#64748B]">Beta</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.beta, 3)}</span>
                <span className="text-[#64748B]">Trailing EPS</span>
                <span className="text-right font-mono">{formatMarketNumber(selectedOverview?.quote.eps_trailing)}</span>
              </CardContent>
            </Card>

            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Quantour-Calculated Returns & Technicals</CardTitle>
                <CardDescription>Deterministic OHLCV transformations (Non-advice)</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-2 gap-y-2 text-xs">
                <span className="text-[#64748B]">1W / 1M Return</span>
                <span className="text-right font-mono">
                  {formatSignedPct(indicatorsData?.returns?.["1w"]?.return_pct)} / {formatSignedPct(indicatorsData?.returns?.["1m"]?.return_pct)}
                </span>
                <span className="text-[#64748B]">3M / 1Y Return</span>
                <span className="text-right font-mono">
                  {formatSignedPct(indicatorsData?.returns?.["3m"]?.return_pct)} / {formatSignedPct(indicatorsData?.returns?.["1y"]?.return_pct)}
                </span>
                <span className="text-[#64748B]">RSI (14) / ATR (14)</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(indicatorsData?.latest_indicators?.rsi_14)} / {formatMarketNumber(indicatorsData?.latest_indicators?.atr_14)}
                </span>
                <span className="text-[#64748B]">MACD Line / Signal</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(indicatorsData?.latest_indicators?.macd_line, 3)} / {formatMarketNumber(indicatorsData?.latest_indicators?.macd_signal, 3)}
                </span>
                <span className="text-[#64748B]">20d Ann Vol / Max DD</span>
                <span className="text-right font-mono">
                  {formatMarketNumber(indicatorsData?.volatility?.realized_volatility_20_ann_pct)}% / {formatMarketNumber(indicatorsData?.volatility?.max_drawdown_pct)}%
                </span>
                <span className="text-[#64748B]">Candle VWAP (approx)</span>
                <span className="text-right font-mono">{formatMarketNumber(indicatorsData?.volume_analytics?.candle_vwap_approx)}</span>
              </CardContent>
            </Card>
          </div>
          {indicatorsData?.disclaimer && (
            <p className="text-[11px] text-[#64748B]">{indicatorsData.disclaimer}</p>
          )}
          {eventMarkersData && eventMarkersData.chart_markers.length > 0 && (
            <Card className="border-[#E2E8F0]">
              <CardHeader className="flex flex-row items-center justify-between pb-2">
                <div>
                  <CardTitle className="text-sm">
                    Corporate Event Window Markers ({eventMarkersData.display_name})
                  </CardTitle>
                  <CardDescription className="text-[11px]">
                    {eventMarkersData.attribution_note}
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setShowEventMarkers((v) => !v)}
                >
                  {showEventMarkers ? "Hide Markers" : "Show Markers"}
                </Button>
              </CardHeader>
              {showEventMarkers && (
                <CardContent className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4 text-xs">
                  {eventMarkersData.chart_markers.slice(0, 8).map((m) => (
                    <div key={m.event_id} className="rounded border border-slate-200 bg-slate-50/70 p-2">
                      <div className="flex items-center justify-between font-mono text-[11px] text-slate-600">
                        <span>{m.time}</span>
                        <span>
                          {m.t0_return_pct !== null && m.t0_return_pct !== undefined
                            ? `T0 ${m.t0_return_pct >= 0 ? "+" : ""}${m.t0_return_pct.toFixed(2)}%`
                            : m.category}
                        </span>
                      </div>
                      <div className="mt-1 font-medium text-slate-900 line-clamp-2">{m.title}</div>
                      <div className="mt-0.5 text-[10px] text-slate-500">
                        {m.category} · {m.materiality}
                      </div>
                    </div>
                  ))}
                </CardContent>
              )}
            </Card>
          )}
        </TabsContent>

        {/* 4. COMPARE & CORRELATION TAB */}
        <TabsContent value="compare" className="space-y-4">
          <Card className="border-[#E2E8F0]">
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2 text-base">
                <BarChart2 className="size-4 text-[#1D4ED8]" />
                Cross-Instrument Performance & Correlation Analysis
              </CardTitle>
              <CardDescription>
                Calendar-date aligned cumulative performance (Base = 100), excess returns, pairwise correlations, and realized beta.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <div className="w-52 space-y-1">
                  <label className="text-[11px] font-medium text-[#64748B]">
                    Benchmark Index
                  </label>
                  <Select value={benchmarkSymbol} onValueChange={setBenchmarkSymbol}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="^NSEI">Nifty 50 (^NSEI)</SelectItem>
                      <SelectItem value="^NSEBANK">Nifty Bank (^NSEBANK)</SelectItem>
                      <SelectItem value="^BSESN">BSE Sensex (^BSESN)</SelectItem>
                      <SelectItem value="^GSPC">S&P 500 (^GSPC)</SelectItem>
                      <SelectItem value="USDINR=X">USD/INR (USDINR=X)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="w-40 space-y-1">
                  <label className="text-[11px] font-medium text-[#64748B]">
                    Interval
                  </label>
                  <Select
                    value={compareInterval}
                    onValueChange={(v) => setCompareInterval(v as MarketInterval)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="1d">Daily (1d)</SelectItem>
                      <SelectItem value="1wk">Weekly (1wk)</SelectItem>
                      <SelectItem value="1h">Hourly (1h)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex-1 space-y-1">
                  <label className="text-[11px] font-medium text-[#64748B]">
                    Compare Basket (click to toggle)
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {instruments.slice(0, 16).map((inst) => {
                      const active = compareSymbols.includes(inst.symbol);
                      return (
                        <Button
                          key={inst.symbol}
                          type="button"
                          size="sm"
                          variant={active ? "default" : "outline"}
                          className="h-7 px-2 text-[11px]"
                          onClick={() =>
                            setCompareSymbols((prev) =>
                              prev.includes(inst.symbol)
                                ? prev.length > 2
                                  ? prev.filter((s) => s !== inst.symbol)
                                  : prev
                                : prev.length < 6
                                  ? [...prev, inst.symbol]
                                  : prev,
                            )
                          }
                        >
                          {inst.symbol}
                        </Button>
                      );
                    })}
                  </div>
                </div>
              </div>

              {compareData && (compareData.warnings?.length ?? 0) > 0 && (
                <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  {(compareData.warnings ?? []).join(" ")}
                </div>
              )}

              {compareData && compareData.status === "ok" ? (
                <>
                  <ComparisonCharts report={compareData} />
                  <div className="overflow-x-auto rounded border border-[#E2E8F0]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-[11px] font-semibold text-[#475569] uppercase">
                        <tr className="border-b border-[#E2E8F0]">
                          <th className="px-3 py-2">Instrument</th>
                          <th className="px-3 py-2">Cur</th>
                          <th className="px-3 py-2 text-right">Aligned Bars</th>
                          <th className="px-3 py-2 text-right">Period Return</th>
                          <th className="px-3 py-2 text-right">Excess vs {compareData.benchmark_symbol}</th>
                          <th className="px-3 py-2 text-right">Ann Vol %</th>
                          <th className="px-3 py-2 text-right">Max Drawdown</th>
                          <th className="px-3 py-2 text-right">Corr</th>
                          <th className="px-3 py-2 text-right">Beta</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E2E8F0]">
                        {(compareData.assets ?? []).map((asset) => (
                          <tr key={asset.symbol}>
                            <td className="px-3 py-2 font-medium text-[#0F172A]">
                              {asset.display_name}{" "}
                              <span className="font-mono text-[#64748B]">({asset.symbol})</span>
                            </td>
                            <td className="px-3 py-2">{asset.currency}</td>
                            <td className="px-3 py-2 text-right font-mono">{asset.overlapping_bars}</td>
                            <td className="px-3 py-2 text-right font-mono">{formatSignedPct(asset.period_return_pct)}</td>
                            <td className="px-3 py-2 text-right font-mono">{formatSignedPct(asset.excess_return_vs_benchmark_pct)}</td>
                            <td className="px-3 py-2 text-right font-mono">{formatMarketNumber(asset.annualized_volatility_pct)}%</td>
                            <td className="px-3 py-2 text-right font-mono">{formatMarketNumber(asset.max_drawdown_pct)}%</td>
                            <td className="px-3 py-2 text-right font-mono">{formatMarketNumber(asset.correlation_vs_benchmark, 3)}</td>
                            <td className="px-3 py-2 text-right font-mono">{formatMarketNumber(asset.beta_vs_benchmark, 3)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : (
                <div className="rounded border border-dashed border-[#CBD5E1] py-10 text-center text-sm text-[#64748B]">
                  Insufficient overlapping candles stored for selected instruments. Run Backfill Watchlist first.
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* 5. DIAGNOSTICS & QUALITY TAB */}
        <TabsContent value="diagnostics" className="space-y-4">
          <div className="grid gap-4 md:grid-cols-3">
            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Database className="size-4 text-[#1D4ED8]" />
                  Local Market Storage
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-1 text-xs">
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Store File</span>
                  <span className="font-mono">{statusData?.db_name ?? "—"}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Size</span>
                  <span className="font-mono">
                    {statusData ? `${(statusData.db_size_bytes / 1024).toFixed(1)} KB` : "—"}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Finalized Candles</span>
                  <span className="font-mono">{statusData?.counts.candles ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Provisional Candles</span>
                  <span className="font-mono">{statusData?.counts.provisional_candles ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Stored Quotes / Ticks</span>
                  <span className="font-mono">
                    {statusData?.counts.quotes ?? 0} / {statusData?.counts.ticks ?? 0}
                  </span>
                </div>
              </CardContent>
            </Card>

            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Activity className="size-4 text-[#0D9488]" />
                  WebSocket Stream Manager
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Stream State</span>
                  <span className="font-mono font-semibold">
                    {String(statusData?.stream?.state ?? "idle")}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Subscribed Symbols</span>
                  <span className="font-mono">
                    {String(statusData?.stream?.subscribed_count ?? 0)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#64748B]">Buffered Ticks</span>
                  <span className="font-mono">
                    {String(statusData?.stream?.buffered_ticks ?? 0)}
                  </span>
                </div>
                <div className="flex gap-2 pt-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null}
                    onClick={() => handleToggleStream("start")}
                  >
                    Start Stream
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null}
                    onClick={() => handleToggleStream("stop")}
                  >
                    Stop Stream
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card className="border-[#E2E8F0]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Quality Event Breakdown</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-[#64748B]">Total Flagged Events</span>
                  <span className="font-mono font-semibold">{qualityData?.total ?? 0}</span>
                </div>
                <Select value={severityFilter} onValueChange={setSeverityFilter}>
                  <SelectTrigger className="h-8 text-xs">
                    <SelectValue placeholder="Filter severity" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All Severities</SelectItem>
                    <SelectItem value="INFO">INFO</SelectItem>
                    <SelectItem value="WARNING">WARNING</SelectItem>
                    <SelectItem value="ERROR">ERROR</SelectItem>
                  </SelectContent>
                </Select>
              </CardContent>
            </Card>
          </div>

          <Card className="border-[#E2E8F0]">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Market Data Quality & Gap Events (Non-Destructive Ledger)</CardTitle>
            </CardHeader>
            <CardContent>
              {qualityData && (qualityData.events?.length ?? 0) > 0 ? (
                <div className="max-h-72 overflow-y-auto rounded border border-[#E2E8F0]">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-[11px] font-semibold text-[#475569] uppercase">
                      <tr className="border-b border-[#E2E8F0]">
                        <th className="px-3 py-2">Severity</th>
                        <th className="px-3 py-2">Symbol</th>
                        <th className="px-3 py-2">Interval</th>
                        <th className="px-3 py-2">Event Type</th>
                        <th className="px-3 py-2">Message</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E2E8F0]">
                      {(qualityData.events ?? []).slice(0, 50).map((ev, idx) => (
                        <tr key={`${String(ev.event_id)}-${idx}`}>
                          <td className="px-3 py-2 font-mono">{String(ev.severity)}</td>
                          <td className="px-3 py-2 font-mono">{String(ev.symbol)}</td>
                          <td className="px-3 py-2 font-mono">{String(ev.interval ?? "—")}</td>
                          <td className="px-3 py-2 font-mono">{String(ev.event_type)}</td>
                          <td className="px-3 py-2 text-[#475569]">{String(ev.message)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-[#64748B]">No quality events recorded for current filter.</p>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
