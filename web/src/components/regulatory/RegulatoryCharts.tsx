"use client";

import type { EChartsOption } from "echarts";
import { EChart } from "@/components/charts/EChart";

export function FxSeriesChart({
  title,
  series,
  unit,
}: {
  title: string;
  series: Array<{ date: string; value: number }>;
  unit: string;
}) {
  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 56, right: 20, top: 28, bottom: 32 },
    xAxis: {
      type: "category",
      data: series.map((d) => d.date),
      axisLabel: { color: "#64748b", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      scale: true,
      name: unit,
      nameTextStyle: { color: "#64748b", fontSize: 11 },
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: [
      {
        name: title,
        type: "line",
        showSymbol: false,
        smooth: false,
        lineStyle: { width: 2, color: "#0f4c81" },
        areaStyle: { color: "rgba(15, 76, 129, 0.08)" },
        data: series.map((d) => d.value),
      },
    ],
  };
  return <EChart option={option} height={280} />;
}

export function PolicyCorridorChart({
  rateHistory,
}: {
  rateHistory: Record<string, Array<{ date: string; value: number }>>;
}) {
  const repo = rateHistory.policy_repo_rate ?? [];
  const sdf = rateHistory.sdf_rate ?? [];
  const msf = rateHistory.msf_rate ?? [];
  const dates = Array.from(
    new Set([...repo, ...sdf, ...msf].map((r) => r.date)),
  ).sort();

  const mapByDate = (rows: Array<{ date: string; value: number }>) => {
    const m = new Map(rows.map((r) => [r.date, r.value]));
    return dates.map((d) => m.get(d) ?? null);
  };

  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 48, right: 20, top: 34, bottom: 32 },
    xAxis: { type: "category", data: dates, axisLabel: { color: "#64748b", fontSize: 11 } },
    yAxis: {
      type: "value",
      scale: true,
      name: "% p.a.",
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: [
      { name: "MSF Ceiling", type: "line", step: "end", connectNulls: true, showSymbol: false, lineStyle: { color: "#dc2626", type: "dashed" }, data: mapByDate(msf) },
      { name: "Policy Repo", type: "line", step: "end", connectNulls: true, showSymbol: false, lineStyle: { color: "#0f4c81", width: 2.5 }, data: mapByDate(repo) },
      { name: "SDF Floor", type: "line", step: "end", connectNulls: true, showSymbol: false, lineStyle: { color: "#0d9488", type: "dashed" }, data: mapByDate(sdf) },
    ],
  };
  return <EChart option={option} height={280} />;
}

export function LiquidityRegimeChart({
  rows,
}: {
  rows: Array<{ date: string; value: number }>;
}) {
  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 68, right: 20, top: 28, bottom: 32 },
    xAxis: { type: "category", data: rows.map((r) => r.date), axisLabel: { color: "#64748b", fontSize: 11 } },
    yAxis: {
      type: "value",
      name: "INR Cr (+ Inj / - Abs)",
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: [
      {
        name: "Net Liquidity (RBI Sec F)",
        type: "bar",
        data: rows.map((r) => ({
          value: r.value,
          itemStyle: { color: r.value >= 0 ? "#dc2626" : "#0d9488" },
        })),
      },
    ],
  };
  return <EChart option={option} height={280} />;
}

export function YieldCurveChart({
  points,
}: {
  points: Array<{ label: string; yield_pct: number | null; as_of_date: string | null }>;
}) {
  const valid = points.filter((p) => p.yield_pct !== null);
  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 48, right: 20, top: 28, bottom: 36 },
    xAxis: {
      type: "category",
      data: valid.map((p) => p.label.replace(" (SGL)", "")),
      axisLabel: { color: "#64748b", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      scale: true,
      name: "% p.a.",
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: [
      {
        name: "SGL Yield Curve",
        type: "line",
        smooth: false,
        symbolSize: 8,
        lineStyle: { width: 2.5, color: "#1d4ed8" },
        itemStyle: { color: "#1d4ed8" },
        data: valid.map((p) => p.yield_pct),
      },
    ],
  };
  return <EChart option={option} height={260} />;
}

export function BankingSystemTrendChart({
  deposits,
  credit,
}: {
  deposits: Array<{ date: string; value: number }>;
  credit: Array<{ date: string; value: number }>;
}) {
  const dates = Array.from(new Set([...deposits, ...credit].map((d) => d.date))).sort();
  const depMap = new Map(deposits.map((d) => [d.date, d.value]));
  const crdMap = new Map(credit.map((d) => [d.date, d.value]));

  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 72, right: 20, top: 34, bottom: 32 },
    xAxis: { type: "category", data: dates, axisLabel: { color: "#64748b", fontSize: 11 } },
    yAxis: {
      type: "value",
      scale: true,
      name: "INR Crore",
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: [
      { name: "SCB Aggregate Deposits", type: "line", showSymbol: false, connectNulls: true, lineStyle: { color: "#0f4c81", width: 2 }, data: dates.map((d) => depMap.get(d) ?? null) },
      { name: "SCB Bank Credit", type: "line", showSymbol: false, connectNulls: true, lineStyle: { color: "#d97706", width: 2 }, data: dates.map((d) => crdMap.get(d) ?? null) },
    ],
  };
  return <EChart option={option} height={280} />;
}

export function SectoralMixBarChart({
  categories,
}: {
  categories: Array<{ display_name: string; value_cr: number; hierarchy_level: number }>;
}) {
  const lvl1 = categories.filter((c) => c.hierarchy_level === 1);
  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 170, right: 24, top: 18, bottom: 28 },
    xAxis: { type: "value", name: "INR Cr", axisLabel: { color: "#64748b", fontSize: 11 } },
    yAxis: {
      type: "category",
      data: lvl1.map((c) => c.display_name),
      axisLabel: { color: "#334155", fontSize: 11 },
    },
    series: [
      {
        name: "Outstanding Credit",
        type: "bar",
        itemStyle: { color: "#0f766e" },
        data: lvl1.map((c) => c.value_cr),
      },
    ],
  };
  return <EChart option={option} height={240} />;
}

export function TraiOperatorShareChart({
  shareHistory,
}: {
  shareHistory: Record<string, Array<{ period_id: string; value: number }>>;
}) {
  const ops = ["jio", "airtel", "vi", "bsnl"];
  const colors: Record<string, string> = {
    jio: "#1d4ed8",
    airtel: "#dc2626",
    vi: "#d97706",
    bsnl: "#0d9488",
  };
  const periods = Array.from(
    new Set(ops.flatMap((op) => (shareHistory[op] ?? []).map((r) => r.period_id))),
  ).sort();

  const option: EChartsOption = {
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 48, right: 20, top: 34, bottom: 32 },
    xAxis: { type: "category", data: periods, axisLabel: { color: "#64748b", fontSize: 11 } },
    yAxis: {
      type: "value",
      scale: true,
      name: "Market Share %",
      axisLabel: { color: "#64748b", fontSize: 11 },
      splitLine: { lineStyle: { color: "#e2e8f0" } },
    },
    series: ops.map((op) => {
      const m = new Map((shareHistory[op] ?? []).map((r) => [r.period_id, r.value]));
      return {
        name: op.toUpperCase(),
        type: "line",
        showSymbol: false,
        connectNulls: true,
        lineStyle: { width: 2, color: colors[op] },
        itemStyle: { color: colors[op] },
        data: periods.map((p) => m.get(p) ?? null),
      };
    }),
  };
  return <EChart option={option} height={280} />;
}
