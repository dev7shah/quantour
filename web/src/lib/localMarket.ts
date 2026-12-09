"use client";

import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiFetch, getApiBaseUrl } from "@/lib/api/client";
import type { components } from "@/lib/api/openapi.market.generated";
import { fetchSystemCapabilities, type SystemCapabilitiesResponse } from "@/lib/operations";

export type MarketSchemas = components["schemas"];
export type MarketInterval = MarketSchemas["MarketCandlesResponse"]["interval"];
export type AdjustmentPolicy = MarketSchemas["MarketCandlesResponse"]["adjustment_policy"];
export type MarketSnapshot = MarketSchemas["MarketSnapshot"];
export type MarketInstrumentItemModel = MarketSchemas["MarketInstrumentItemModel"];
export type MarketInstrumentsResponse = MarketSchemas["MarketInstrumentsResponse"];
export type MarketOverviewResponse = MarketSchemas["quantour__api__schemas_market__MarketOverviewResponse"];
export type MarketOverviewItemModel = MarketSchemas["MarketOverviewItemModel"];
export type MarketQuotesResponse = MarketSchemas["MarketQuotesResponse"];
export type ProviderQuoteRecord = MarketSchemas["ProviderQuoteRecord"];
export type MarketCandlesResponse = MarketSchemas["MarketCandlesResponse"];
export type MarketCandleRecord = MarketSchemas["MarketCandleRecord"];
export type MarketIndicatorsResponse = MarketSchemas["MarketIndicatorsResponse"];
export type MarketCompareResponse = MarketSchemas["MarketCompareResponse"];
export type MarketStatusResponse = MarketSchemas["MarketStatusResponse"];
export type MarketQualityResponse = MarketSchemas["MarketQualityResponse"];
export type MarketRefreshRequest = MarketSchemas["MarketRefreshRequest"];
export type MarketRefreshResponse = MarketSchemas["MarketRefreshResponse"];
export type MarketWatchlistResponse = MarketSchemas["MarketWatchlistResponse"];
export type MarketStreamControlResponse = MarketSchemas["MarketStreamControlResponse"];

export const MARKET_INTERVAL_OPTIONS: { value: MarketInterval; label: string }[] = [
  { value: "1m", label: "1m (~7d)" },
  { value: "2m", label: "2m (~60d)" },
  { value: "5m", label: "5m (~60d)" },
  { value: "15m", label: "15m (~60d)" },
  { value: "30m", label: "30m (~60d)" },
  { value: "1h", label: "1h (~2y)" },
  { value: "1d", label: "1d (Daily)" },
  { value: "1wk", label: "1wk (Weekly)" },
  { value: "1mo", label: "1mo (Monthly)" },
];

export const MARKET_GROUP_LABELS: Record<string, string> = {
  indian_indices: "Indian Indices",
  telecom_peers: "Telecom & Parent Peers",
  banking_core: "Core Covered Banks",
  banking_peers: "Additional NSE Banks",
  global_benchmarks: "Global Benchmarks",
  fx: "Currency Pairs",
  commodities: "Commodities",
};

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

function isLocalHostname(hostname: string): boolean {
  return LOOPBACK_HOSTS.has(hostname.toLowerCase());
}

export function isLocalMarketBrowser(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const apiHost = new URL(getApiBaseUrl(), window.location.origin).hostname;
    return isLocalHostname(window.location.hostname) && isLocalHostname(apiHost);
  } catch {
    return false;
  }
}

export function useLocalMarketBrowser(): boolean {
  const isLoopback = useSyncExternalStore(
    () => () => {},
    isLocalMarketBrowser,
    () => false,
  );
  const { data } = useQuery<SystemCapabilitiesResponse>({
    queryKey: ["system-capabilities"],
    queryFn: ({ signal }) => fetchSystemCapabilities(signal),
    enabled: isLoopback,
    staleTime: 60_000,
    retry: false,
  });
  if (!isLoopback) return false;
  if (!data) return true;
  return Boolean(data.deployment_mode === "local" && data.local_market_enabled);
}

export function useSystemCapabilities() {
  const isLoopback = useSyncExternalStore(
    () => () => {},
    isLocalMarketBrowser,
    () => false,
  );
  const query = useQuery<SystemCapabilitiesResponse>({
    queryKey: ["system-capabilities"],
    queryFn: ({ signal }) => fetchSystemCapabilities(signal),
    staleTime: 60_000,
    retry: false,
  });
  const caps = query.data;
  const isLocalDeployment = Boolean(isLoopback && caps && caps.deployment_mode === "local");
  return {
    ...query,
    capabilities: caps ?? null,
    isLoopback,
    localMarketEnabled: Boolean(isLocalDeployment && caps?.local_market_enabled),
    localCorporateEnabled: Boolean(isLocalDeployment && caps?.local_corporate_enabled),
    localOpsEnabled: Boolean(isLocalDeployment && caps?.local_ops_enabled),
    byokSupported: Boolean(isLocalDeployment && caps?.byok_supported),
  };
}

export function fetchMarketSnapshot(
  symbol: string,
  interval: MarketInterval,
  signal?: AbortSignal,
  offline = false,
): Promise<MarketSnapshot> {
  return apiFetch<MarketSnapshot>("/api/v1/local/market", {
    params: { symbol, interval, offline },
    signal,
  });
}

export function fetchMarketInstruments(
  params?: { group?: string; search?: string },
  signal?: AbortSignal,
): Promise<MarketInstrumentsResponse> {
  return apiFetch<MarketInstrumentsResponse>("/api/v1/local/market/instruments", {
    params,
    signal,
  });
}

export function fetchMarketOverview(
  params?: { group?: string; refresh?: boolean; offline?: boolean },
  signal?: AbortSignal,
): Promise<MarketOverviewResponse> {
  return apiFetch<MarketOverviewResponse>("/api/v1/local/market/overview", {
    params,
    signal,
  });
}

export function fetchMarketQuotes(
  params?: { symbols?: string; refresh?: boolean; offline?: boolean },
  signal?: AbortSignal,
): Promise<MarketQuotesResponse> {
  return apiFetch<MarketQuotesResponse>("/api/v1/local/market/quotes", {
    params,
    signal,
  });
}

export function fetchMarketCandles(
  params: {
    symbol: string;
    interval: MarketInterval;
    start?: string;
    end?: string;
    limit?: number;
    adjustment_policy?: AdjustmentPolicy;
    include_provisional?: boolean;
    refresh?: boolean;
    offline?: boolean;
  },
  signal?: AbortSignal,
): Promise<MarketCandlesResponse> {
  return apiFetch<MarketCandlesResponse>("/api/v1/local/market/candles", {
    params,
    signal,
  });
}

export function fetchMarketIndicators(
  params: {
    symbol: string;
    interval: MarketInterval;
    start?: string;
    end?: string;
    limit?: number;
    adjustment_policy?: AdjustmentPolicy;
    include_series?: boolean;
    refresh?: boolean;
    offline?: boolean;
  },
  signal?: AbortSignal,
): Promise<MarketIndicatorsResponse> {
  return apiFetch<MarketIndicatorsResponse>("/api/v1/local/market/indicators", {
    params,
    signal,
  });
}

export function fetchMarketComparison(
  params: {
    symbols: string;
    benchmark?: string;
    interval?: MarketInterval;
    start?: string;
    end?: string;
    corr_window?: number;
    adjustment_policy?: AdjustmentPolicy;
    limit?: number;
    refresh?: boolean;
    offline?: boolean;
  },
  signal?: AbortSignal,
): Promise<MarketCompareResponse> {
  return apiFetch<MarketCompareResponse>("/api/v1/local/market/compare", {
    params,
    signal,
  });
}

export function fetchMarketStatus(signal?: AbortSignal): Promise<MarketStatusResponse> {
  return apiFetch<MarketStatusResponse>("/api/v1/local/market/status", { signal });
}

export function fetchMarketQuality(
  params?: { symbol?: string; severity?: string; limit?: number },
  signal?: AbortSignal,
): Promise<MarketQualityResponse> {
  return apiFetch<MarketQualityResponse>("/api/v1/local/market/quality", {
    params,
    signal,
  });
}

export function updateMarketWatchlist(
  symbols: string[],
  watchlist_id = "default",
): Promise<MarketWatchlistResponse> {
  return apiFetch<MarketWatchlistResponse>("/api/v1/local/market/watchlist", {
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbols, watchlist_id }),
    },
  });
}

export function refreshMarketData(payload: {
  symbols?: string[] | null;
  force?: boolean;
  offline?: boolean;
  include_history?: boolean;
  intervals?: MarketInterval[];
  period?: string | null;
  incremental?: boolean;
  export_parquet?: boolean;
}): Promise<MarketRefreshResponse> {
  return apiFetch<MarketRefreshResponse>("/api/v1/local/market/refresh", {
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}

export function controlMarketStream(payload: {
  action: "start" | "stop" | "status";
  symbols?: string[] | null;
  force_even_if_closed?: boolean;
}): Promise<MarketStreamControlResponse> {
  return apiFetch<MarketStreamControlResponse>("/api/v1/local/market/stream", {
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}
