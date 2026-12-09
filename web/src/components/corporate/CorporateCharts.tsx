"use client";

import type { EChartsOption } from "echarts";
import { EChart } from "@/components/charts/EChart";
import type { CorporateActionAnalyticsResponse, EventReactionItem } from "@/lib/corporate";

export function DividendHistoryChart({
  analytics,
}: {
  analytics: CorporateActionAnalyticsResponse;
}) {
  const ordered = [...analytics.dividend_timeline]
    .filter((d) => d.ex_date && d.dividend_amount > 0)
    .reverse();

  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 48, right: 20, top: 28, bottom: 38 },
    xAxis: {
      type: "category",
      data: ordered.map((d) => d.ex_date ?? ""),
      axisLabel: { color: "#94a3b8", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      name: analytics.dividend_currency ?? "INR",
      axisLabel: { color: "#94a3b8", fontSize: 11 },
      splitLine: { lineStyle: { color: "rgba(148,163,184,0.14)" } },
    },
    series: [
      {
        name: "Dividend / Share",
        type: "bar",
        data: ordered.map((d) => d.dividend_amount),
        itemStyle: { color: "#38bdf8", borderRadius: [4, 4, 0, 0] },
      },
    ],
  };

  return (
    <EChart
      option={option}
      height={240}
      ariaLabel="Corporate dividend timeline bar chart"
    />
  );
}

export function EventReactionChart({ reactions }: { reactions: EventReactionItem[] }) {
  const withData = reactions.filter((r) => r.data_available && r.t0_return_pct !== null).slice(0, 12).reverse();
  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    legend: {
      data: ["T0 Return %", "T+5 Return %", "Excess vs Benchmark %"],
      textStyle: { color: "#cbd5e1", fontSize: 11 },
    },
    grid: { left: 48, right: 20, top: 36, bottom: 48 },
    xAxis: {
      type: "category",
      data: withData.map((r) => `${r.effective_session_date} (${r.primary_category.slice(0, 8)})`),
      axisLabel: { color: "#94a3b8", fontSize: 10, rotate: 18 },
    },
    yAxis: {
      type: "value",
      name: "%",
      axisLabel: { color: "#94a3b8", fontSize: 11 },
      splitLine: { lineStyle: { color: "rgba(148,163,184,0.14)" } },
    },
    series: [
      {
        name: "T0 Return %",
        type: "bar",
        data: withData.map((r) => r.t0_return_pct ?? 0),
        itemStyle: { color: "#38bdf8" },
      },
      {
        name: "T+5 Return %",
        type: "bar",
        data: withData.map((r) => r.t5_return_pct ?? 0),
        itemStyle: { color: "#f59e0b" },
      },
      {
        name: "Excess vs Benchmark %",
        type: "line",
        smooth: false,
        data: withData.map((r) => r.excess_t5_return_pct ?? r.excess_t0_return_pct ?? 0),
        lineStyle: { width: 2, color: "#10b981" },
        itemStyle: { color: "#10b981" },
      },
    ],
  };

  return (
    <EChart
      option={option}
      height={260}
      ariaLabel="Corporate disclosure event-window returns and benchmark excess chart"
    />
  );
}
