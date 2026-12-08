"use client";

import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { EChart } from "@/components/charts/EChart";
import type {
  MarketCandleRecord,
  MarketCompareResponse,
  MarketIndicatorsResponse,
} from "@/lib/localMarket";

interface MarketDetailChartsProps {
  symbol: string;
  currency: string;
  candles: MarketCandleRecord[];
  indicators: MarketIndicatorsResponse | null;
  overlays: {
    sma20: boolean;
    sma50: boolean;
    bollinger: boolean;
    vwap: boolean;
  };
  oscillator: "rsi" | "macd";
}

function formatAxisLabel(tsExchange: string, isIntraday: boolean): string {
  if (!tsExchange) return "";
  if (!isIntraday) return tsExchange.slice(0, 10);
  // e.g. 2026-12-07T15:25:00+05:30 -> 12-07 15:25
  return `${tsExchange.slice(5, 10)} ${tsExchange.slice(11, 16)}`;
}

function downsampleCandles(candles: MarketCandleRecord[], maxBars = 600): MarketCandleRecord[] {
  if (candles.length <= maxBars) return candles;
  const step = Math.ceil(candles.length / maxBars);
  const out: MarketCandleRecord[] = [];
  for (let i = 0; i < candles.length; i += step) {
    const chunk = candles.slice(i, i + step);
    const first = chunk[0];
    const last = chunk[chunk.length - 1];
    if (!first || !last) continue;
    let hi = -Infinity;
    let lo = Infinity;
    let volSum = 0;
    let hasVol = false;
    for (const bar of chunk) {
      if (bar.high > hi) hi = bar.high;
      if (bar.low < lo) lo = bar.low;
      if (bar.volume !== null && bar.volume !== undefined) {
        volSum += bar.volume;
        hasVol = true;
      }
    }
    out.push({
      ...last,
      open: first.open,
      high: hi,
      low: lo,
      close: last.close,
      volume: hasVol ? volSum : null,
      is_provisional: chunk.some((b) => b.is_provisional),
    });
  }
  return out;
}

export function MarketDetailCharts({
  symbol,
  currency,
  candles,
  indicators,
  overlays,
  oscillator,
}: MarketDetailChartsProps) {
  const isIntraday = useMemo(() => {
    const iv = indicators?.interval;
    return iv !== undefined && !["1d", "1wk", "1mo"].includes(iv);
  }, [indicators?.interval]);

  const sampledCandles = useMemo(() => downsampleCandles(candles, 600), [candles]);

  const seriesByTs = useMemo(() => {
    const map = new Map<string, NonNullable<MarketIndicatorsResponse["series"]>[number]>();
    for (const pt of indicators?.series ?? []) {
      map.set(pt.timestamp_utc, pt);
    }
    return map;
  }, [indicators]);

  const candleOption = useMemo<EChartsOption>(() => {
    const labels = sampledCandles.map((c) => formatAxisLabel(c.timestamp_exchange, isIntraday));
    const ohlc = sampledCandles.map((c) => [c.open, c.close, c.low, c.high]);
    const vols = sampledCandles.map((c) => c.volume ?? 0);
    const hasVolume = sampledCandles.some((c) => (c.volume ?? 0) > 0);

    const extraSeries: EChartsOption["series"] = [];
    if (overlays.sma20) {
      extraSeries.push({
        name: "SMA 20",
        type: "line",
        data: sampledCandles.map((c) => seriesByTs.get(c.timestamp_utc)?.sma_20 ?? null),
        showSymbol: false,
        sampling: "lttb",
        lineStyle: { width: 1.5, color: "#1D4ED8" },
      });
    }
    if (overlays.sma50) {
      extraSeries.push({
        name: "SMA 50",
        type: "line",
        data: sampledCandles.map((c) => seriesByTs.get(c.timestamp_utc)?.sma_50 ?? null),
        showSymbol: false,
        sampling: "lttb",
        lineStyle: { width: 1.5, color: "#D97706" },
      });
    }
    if (overlays.bollinger) {
      extraSeries.push(
        {
          name: "BB Upper",
          type: "line",
          data: sampledCandles.map((c) => seriesByTs.get(c.timestamp_utc)?.bb_upper ?? null),
          showSymbol: false,
          sampling: "lttb",
          lineStyle: { width: 1, type: "dashed", color: "#64748B" },
        },
        {
          name: "BB Lower",
          type: "line",
          data: sampledCandles.map((c) => seriesByTs.get(c.timestamp_utc)?.bb_lower ?? null),
          showSymbol: false,
          sampling: "lttb",
          lineStyle: { width: 1, type: "dashed", color: "#64748B" },
        },
      );
    }
    if (overlays.vwap) {
      extraSeries.push({
        name: "Candle VWAP (approx)",
        type: "line",
        data: sampledCandles.map((c) => seriesByTs.get(c.timestamp_utc)?.candle_vwap_approx ?? null),
        showSymbol: false,
        sampling: "lttb",
        lineStyle: { width: 1.5, type: "dotted", color: "#0D9488" },
      });
    }

    const baseSeries: EChartsOption["series"] = [
      {
        name: symbol,
        type: "candlestick",
        data: ohlc,
        itemStyle: {
          color: "#0F766E",
          color0: "#DC2626",
          borderColor: "#0F766E",
          borderColor0: "#DC2626",
        },
      },
      ...extraSeries,
    ];

    if (hasVolume) {
      baseSeries.push({
        name: "Volume",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: vols,
        itemStyle: { color: "#94A3B8", opacity: 0.7 },
      });
    }

    return {
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      legend: { top: 0, textStyle: { fontSize: 11, color: "#475569" } },
      grid: hasVolume
        ? [
            { left: 56, right: 20, top: 36, height: "58%" },
            { left: 56, right: 20, top: "73%", height: "16%" },
          ]
        : [{ left: 56, right: 20, top: 36, bottom: 48 }],
      xAxis: hasVolume
        ? [
            { type: "category", data: labels, boundaryGap: true, axisLabel: { show: false } },
            { type: "category", gridIndex: 1, data: labels, boundaryGap: true, axisLabel: { fontSize: 10, color: "#64748B" } },
          ]
        : [{ type: "category", data: labels, boundaryGap: true, axisLabel: { fontSize: 10, color: "#64748B" } }],
      yAxis: hasVolume
        ? [
            { scale: true, name: currency, nameTextStyle: { fontSize: 10, color: "#64748B" }, splitLine: { lineStyle: { color: "#F1F5F9" } } },
            { scale: true, gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
          ]
        : [{ scale: true, name: currency, nameTextStyle: { fontSize: 10, color: "#64748B" }, splitLine: { lineStyle: { color: "#F1F5F9" } } }],
      dataZoom: [
        { type: "inside", xAxisIndex: hasVolume ? [0, 1] : [0], start: sampledCandles.length > 160 ? 50 : 0, end: 100 },
        { type: "slider", xAxisIndex: hasVolume ? [0, 1] : [0], bottom: 4, height: 18 },
      ],
      series: baseSeries,
    };
  }, [sampledCandles, currency, isIntraday, overlays, seriesByTs, symbol]);

  const oscOption = useMemo<EChartsOption>(() => {
    const pts = indicators?.series ?? [];
    const labels = pts.map((p) => formatAxisLabel(p.timestamp_exchange, isIntraday));
    if (oscillator === "rsi") {
      return {
        tooltip: { trigger: "axis" },
        grid: { left: 48, right: 20, top: 28, bottom: 26 },
        xAxis: { type: "category", data: labels, axisLabel: { fontSize: 10, color: "#64748B" } },
        yAxis: {
          type: "value",
          min: 0,
          max: 100,
          splitNumber: 4,
          axisLabel: { fontSize: 10, color: "#64748B" },
          splitLine: { lineStyle: { color: "#F1F5F9" } },
        },
        series: [
          {
            name: "RSI (14)",
            type: "line",
            data: pts.map((p) => p.rsi_14),
            showSymbol: false,
            lineStyle: { width: 1.8, color: "#1D4ED8" },
            markLine: {
              silent: true,
              symbol: "none",
              lineStyle: { type: "dashed", color: "#94A3B8" },
              data: [{ yAxis: 70 }, { yAxis: 30 }],
            },
          },
        ],
      };
    }

    return {
      tooltip: { trigger: "axis" },
      legend: { top: 0, textStyle: { fontSize: 11, color: "#475569" } },
      grid: { left: 48, right: 20, top: 32, bottom: 26 },
      xAxis: { type: "category", data: labels, axisLabel: { fontSize: 10, color: "#64748B" } },
      yAxis: { type: "value", scale: true, axisLabel: { fontSize: 10, color: "#64748B" }, splitLine: { lineStyle: { color: "#F1F5F9" } } },
      series: [
        {
          name: "MACD Histogram",
          type: "bar",
          data: pts.map((p) => p.macd_histogram),
          itemStyle: { color: "#94A3B8" },
        },
        {
          name: "MACD (12,26)",
          type: "line",
          data: pts.map((p) => p.macd_line),
          showSymbol: false,
          lineStyle: { width: 1.6, color: "#1D4ED8" },
        },
        {
          name: "Signal (9)",
          type: "line",
          data: pts.map((p) => p.macd_signal),
          showSymbol: false,
          lineStyle: { width: 1.6, color: "#DC2626" },
        },
      ],
    };
  }, [indicators?.series, isIntraday, oscillator]);

  return (
    <div className="space-y-4">
      <EChart option={candleOption} height={380} ariaLabel={`${symbol} OHLCV candlestick chart`} />
      {(indicators?.series?.length ?? 0) > 0 && (
        <EChart option={oscOption} height={190} ariaLabel={`${symbol} ${oscillator.toUpperCase()} technical oscillator`} />
      )}
    </div>
  );
}

const COMPARE_PALETTE = ["#1D4ED8", "#DC2626", "#0D9488", "#D97706", "#7C3AED", "#0F172A"];

export function ComparisonCharts({ report }: { report: MarketCompareResponse }) {
  const perfOption = useMemo<EChartsOption>(() => {
    const rows = report.normalized_series ?? [];
    const assets = report.assets ?? [];
    const keys = rows.map((r) => r.aligned_key);
    const symbols = assets.map((a) => a.symbol);
    return {
      tooltip: { trigger: "axis" },
      legend: { top: 0, textStyle: { fontSize: 11, color: "#475569" } },
      grid: { left: 52, right: 20, top: 36, bottom: 28 },
      xAxis: { type: "category", data: keys, axisLabel: { fontSize: 10, color: "#64748B" } },
      yAxis: {
        type: "value",
        scale: true,
        name: "Base = 100",
        nameTextStyle: { fontSize: 10, color: "#64748B" },
        splitLine: { lineStyle: { color: "#F1F5F9" } },
      },
      series: symbols.map((sym, idx) => ({
        name: sym,
        type: "line",
        showSymbol: false,
        data: rows.map((r) => (r.values ?? {})[sym] ?? null),
        lineStyle: { width: 2, color: COMPARE_PALETTE[idx % COMPARE_PALETTE.length] },
      })),
    };
  }, [report]);

  const corrOption = useMemo<EChartsOption>(() => {
    const syms = (report.assets ?? []).map((a) => a.symbol);
    const idxMap = new Map(syms.map((s, i) => [s, i]));
    const data: Array<[number, number, number | string]> = [];
    for (const entry of report.correlation_matrix ?? []) {
      const i = idxMap.get(entry.symbol_a);
      const j = idxMap.get(entry.symbol_b);
      if (i !== undefined && j !== undefined) {
        data.push([j, i, entry.correlation !== null && entry.correlation !== undefined ? Number(entry.correlation.toFixed(2)) : "-"]);
      }
    }
    return {
      tooltip: { position: "top" },
      grid: { left: 96, right: 24, top: 20, bottom: 48 },
      xAxis: { type: "category", data: syms, axisLabel: { fontSize: 10, rotate: 20 } },
      yAxis: { type: "category", data: syms, axisLabel: { fontSize: 10 } },
      visualMap: {
        min: -1,
        max: 1,
        calculable: false,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        inRange: { color: ["#DC2626", "#F8FAFC", "#1D4ED8"] },
      },
      series: [
        {
          name: "Correlation",
          type: "heatmap",
          data,
          label: { show: true, fontSize: 11 },
        },
      ],
    };
  }, [report]);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <EChart option={perfOption} height={320} ariaLabel="Normalized base-100 market comparison chart" />
      <EChart option={corrOption} height={320} ariaLabel="Return correlation matrix heatmap" />
    </div>
  );
}
