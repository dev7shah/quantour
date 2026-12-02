"use client";

import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { StateBanner } from "@/components/common/StateBanner";
import type { TelecomDecompositionModel } from "@/lib/api/types";
import { getCompanyName } from "@/lib/constants";
import {
  formatInrCrore,
  formatNumber,
  formatPeriodShort,
} from "@/lib/format";
import { cn } from "@/lib/utils";
import { EChart } from "./EChart";

export interface WaterfallDecompositionChartProps {
  item: TelecomDecompositionModel;
  height?: number;
  className?: string;
}

function formatSignedCr(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${formatInrCrore(val, 1)}`;
}

export function WaterfallDecompositionChart({
  item,
  height = 300,
  className,
}: WaterfallDecompositionChartProps) {
  const isComplete =
    item.status === "ok" &&
    item.start_model_revenue !== null &&
    item.start_model_revenue !== undefined &&
    item.end_model_revenue !== null &&
    item.end_model_revenue !== undefined &&
    item.subscriber_effect !== null &&
    item.subscriber_effect !== undefined &&
    item.arpu_effect !== null &&
    item.arpu_effect !== undefined &&
    item.interaction_effect !== null &&
    item.interaction_effect !== undefined;

  const option = useMemo<EChartsOption>(() => {
    if (!isComplete) return {};

    const startVal = item.start_model_revenue ?? 0;
    const subEffect = item.subscriber_effect ?? 0;
    const arpuEffect = item.arpu_effect ?? 0;
    const interEffect = item.interaction_effect ?? 0;
    const endVal = item.end_model_revenue ?? 0;

    const categories = [
      `Start Model Rev\n(${formatPeriodShort(item.start_period)})`,
      "Subscriber\nEffect",
      "ARPU\nEffect",
      "Interaction\nEffect",
      `End Model Rev\n(${formatPeriodShort(item.end_period)})`,
    ];

    let acc = startVal;
    const stepHelper = (delta: number) => {
      const base = delta >= 0 ? acc : acc + delta;
      acc += delta;
      return { base, barHeight: Math.abs(delta), signed: delta };
    };

    const s1 = stepHelper(subEffect);
    const s2 = stepHelper(arpuEffect);
    const s3 = stepHelper(interEffect);

    const baseData = [0, s1.base, s2.base, s3.base, 0];

    const barItems = [
      {
        value: startVal,
        signed: startVal,
        isTotal: true,
        itemStyle: { color: "#334155", borderRadius: [2, 2, 0, 0] },
      },
      {
        value: s1.barHeight,
        signed: s1.signed,
        isTotal: false,
        itemStyle: {
          color: s1.signed >= 0 ? "#059669" : "#DC2626",
          borderRadius: [2, 2, 0, 0],
        },
      },
      {
        value: s2.barHeight,
        signed: s2.signed,
        isTotal: false,
        itemStyle: {
          color: s2.signed >= 0 ? "#059669" : "#DC2626",
          borderRadius: [2, 2, 0, 0],
        },
      },
      {
        value: s3.barHeight,
        signed: s3.signed,
        isTotal: false,
        itemStyle: {
          color: s3.signed >= 0 ? "#0F766E" : "#DC2626",
          borderRadius: [2, 2, 0, 0],
        },
      },
      {
        value: endVal,
        signed: endVal,
        isTotal: true,
        itemStyle: { color: "#1D4ED8", borderRadius: [2, 2, 0, 0] },
      },
    ];

    const minY = Math.max(
      0,
      Math.floor(
        Math.min(startVal, endVal, s1.base, s2.base, s3.base) * 0.85,
      ),
    );

    return {
      animation: false,
      grid: {
        top: 32,
        right: 16,
        bottom: 42,
        left: 16,
        containLabel: true,
      },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: "#FFFFFF",
        borderColor: "#E2E8F0",
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: "#0F172A", fontSize: 11 },
        formatter: (rawParams) => {
          const params = Array.isArray(rawParams) ? rawParams : [rawParams];
          const idx = params[0]?.dataIndex ?? 0;
          const entry = barItems[idx];
          const cat = (categories[idx] ?? "").replaceAll("\n", " ");
          if (!entry) return "";
          const formatted = entry.isTotal
            ? formatInrCrore(entry.signed, 1)
            : formatSignedCr(entry.signed);
          return (
            `<div style="font-weight:600;margin-bottom:3px;">${cat}</div>` +
            `<div style="font-family:var(--font-mono),monospace;font-weight:600;">${formatted}</div>` +
            `<div style="color:#475569;font-size:10px;margin-top:2px;">Scope: ${item.reporting_scope}</div>`
          );
        },
      },
      xAxis: {
        type: "category",
        data: categories,
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#0F172A",
          fontSize: 10,
          interval: 0,
          lineHeight: 14,
        },
      },
      yAxis: {
        type: "value",
        min: minY,
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
          formatter: (v: number) => formatInrCrore(v, 0),
        },
      },
      series: [
        {
          name: "Base",
          type: "bar",
          stack: "waterfall",
          silent: true,
          itemStyle: {
            borderColor: "transparent",
            color: "transparent",
          },
          emphasis: {
            itemStyle: {
              borderColor: "transparent",
              color: "transparent",
            },
          },
          data: baseData,
        },
        {
          name: "Bridge",
          type: "bar",
          stack: "waterfall",
          barMaxWidth: 44,
          label: {
            show: true,
            position: "top",
            color: "#0F172A",
            fontSize: 10,
            fontFamily: "var(--font-mono), monospace",
            formatter: (params) => {
              const entry = barItems[params.dataIndex];
              if (!entry) return "";
              return entry.isTotal
                ? formatInrCrore(entry.signed, 0)
                : formatSignedCr(entry.signed);
            },
          },
          data: barItems,
        },
      ],
    };
  }, [isComplete, item]);

  if (!isComplete) {
    const primaryDiag = item.diagnostics?.[0];
    return (
      <div className={cn("space-y-3", className)}>
        <StateBanner
          variant={item.status === "blocked" ? "blocked" : "insufficient_data"}
          title={`${getCompanyName(item.company_id)} (${item.reporting_scope}) — Decomposition ${item.status === "blocked" ? "Blocked" : "Unavailable"}`}
          code={primaryDiag?.code ?? item.status.toUpperCase()}
          message={
            primaryDiag?.message ??
            `Revenue decomposition requires revenue, ARPU, and subscribers in the identical reporting_scope ('${item.reporting_scope}') at both endpoints (${item.start_period} and ${item.end_period}).`
          }
        />
        <DiagnosticsPanel
          diagnostics={item.diagnostics}
          limitations={item.limitations}
          defaultExpanded={false}
        />
      </div>
    );
  }

  const maxAbsChange = Math.max(
    1,
    Math.abs(item.reported_revenue_change ?? 0),
    Math.abs(item.model_revenue_change ?? 0),
    Math.abs(item.unexplained_residual ?? 0),
  );

  const reconciliationBars = [
    {
      label: "Model Revenue Change (Subs + ARPU + Interaction)",
      value: item.model_revenue_change ?? 0,
      color: "bg-[#1D4ED8]",
    },
    {
      label: "Reported Operating Revenue Change",
      value: item.reported_revenue_change ?? 0,
      color: "bg-[#0F172A]",
    },
    {
      label: "Unexplained Residual (Non-Subscriber / Enterprise / Timing)",
      value: item.unexplained_residual ?? 0,
      color: "bg-amber-600",
    },
  ];

  return (
    <div className={cn("space-y-3", className)}>
      <div className="rounded border border-[#E2E8F0] bg-white p-3">
        <EChart
          option={option}
          height={height}
          ariaLabel={`Revenue decomposition bridge for ${item.company_id}`}
        />
      </div>

      {/* Explicit Model vs Reported Change & Unexplained Residual comparison */}
      <div className="grid gap-3 rounded border border-[#E2E8F0] bg-slate-50/70 p-3 lg:grid-cols-12">
        <div className="space-y-2 lg:col-span-7">
          <div className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
            Model vs. Reported Revenue Reconciliation (INR Cr)
          </div>
          {reconciliationBars.map((bar) => {
            const widthPct = Math.min(
              100,
              Math.max(4, (Math.abs(bar.value) / maxAbsChange) * 100),
            );
            return (
              <div key={bar.label} className="space-y-1">
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="text-[#475569]">{bar.label}</span>
                  <span className="font-mono font-semibold text-[#0F172A] tabular-nums">
                    {formatSignedCr(bar.value)}
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-sm bg-slate-200">
                  <div
                    className={cn("h-full", bar.color)}
                    style={{ width: `${widthPct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>

        <div className="grid grid-cols-2 gap-2 border-t border-[#E2E8F0] pt-2.5 text-[11px] lg:col-span-5 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-3">
          <div>
            <div className="text-[10px] text-[#475569] uppercase">
              Reported Start → End
            </div>
            <div className="mt-0.5 font-mono font-semibold text-[#0F172A] tabular-nums">
              {formatInrCrore(item.start_reported_revenue, 0)} →{" "}
              {formatInrCrore(item.end_reported_revenue, 0)}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[#475569] uppercase">
              Model / Reported Ratio
            </div>
            <div className="mt-0.5 font-mono font-semibold text-[#0F172A] tabular-nums">
              {formatNumber(item.model_to_reported_ratio_start, 3)} →{" "}
              {formatNumber(item.model_to_reported_ratio_end, 3)}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[#475569] uppercase">
              Subscribers ({formatPeriodShort(item.start_period)} →{" "}
              {formatPeriodShort(item.end_period)})
            </div>
            <div className="mt-0.5 font-mono text-[#0F172A] tabular-nums">
              {formatNumber(item.start_subscribers_m, 1)}M →{" "}
              {formatNumber(item.end_subscribers_m, 1)}M
            </div>
          </div>
          <div>
            <div className="text-[10px] text-[#475569] uppercase">
              ARPU ({formatPeriodShort(item.start_period)} →{" "}
              {formatPeriodShort(item.end_period)})
            </div>
            <div className="mt-0.5 font-mono text-[#0F172A] tabular-nums">
              ₹{formatNumber(item.start_arpu_inr, 1)} → ₹
              {formatNumber(item.end_arpu_inr, 1)}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
