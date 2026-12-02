"use client";

import { useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { StateBanner } from "@/components/common/StateBanner";
import type { IndAs116ReconciliationResponse } from "@/lib/api/types";
import { getCompanyName } from "@/lib/constants";
import {
  formatInrCrore,
  formatPercent,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { cn } from "@/lib/utils";
import { EChart } from "./EChart";

export interface IndAsWedgeChartProps {
  response: IndAs116ReconciliationResponse;
  height?: number;
  className?: string;
}

export function IndAsWedgeChart({
  response,
  height = 280,
  className,
}: IndAsWedgeChartProps) {
  const [leftView, setLeftView] = useState<"margins" | "wedge">("margins");

  const validItems = useMemo(() => {
    return [...(response.items ?? [])]
      .filter((item) => item.status === "ok" && item.value !== null && item.value !== undefined)
      .sort((a, b) => a.period.localeCompare(b.period));
  }, [response.items]);

  const marginOption = useMemo<EChartsOption>(() => {
    const periods = validItems.map((i) => i.period);

    if (leftView === "wedge") {
      return {
        animation: false,
        grid: {
          top: 34,
          right: 16,
          bottom: 28,
          left: 12,
          containLabel: true,
        },
        legend: {
          top: 4,
          left: 4,
          textStyle: { color: "#475569", fontSize: 11 },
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
            const item = validItems[idx];
            if (!item?.value) return "";
            const v = item.value;
            return (
              `<div style="font-weight:600;margin-bottom:4px;">${formatPeriodShort(item.period)} (${item.period})</div>` +
              `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Accounting Margin Wedge</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatPpChange(v.accounting_margin_wedge_pp)}</span></div>` +
              `<div style="display:flex;justify-content:space-between;gap:14px;color:#475569;"><span>Post-Ind AS 116 Margin</span><span style="font-family:var(--font-mono),monospace;">${formatPercent(v.post_indas116_margin_pct)}</span></div>` +
              `<div style="display:flex;justify-content:space-between;gap:14px;color:#475569;"><span>Pre-Ind AS 116 Cash Margin</span><span style="font-family:var(--font-mono),monospace;">${formatPercent(v.pre_indas116_cash_margin_pct)}</span></div>`
            );
          },
        },
        xAxis: {
          type: "category",
          data: periods,
          axisLine: { lineStyle: { color: "#CBD5E1" } },
          axisTick: { show: false },
          axisLabel: {
            color: "#475569",
            fontSize: 10,
            formatter: (v: string) => formatPeriodShort(v),
          },
        },
        yAxis: {
          type: "value",
          splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
          axisLabel: {
            color: "#475569",
            fontSize: 10,
            fontFamily: "var(--font-mono), monospace",
            formatter: (v: number) => `${v} pp`,
          },
        },
        series: [
          {
            name: "Accounting Margin Wedge (pp)",
            type: "bar",
            barMaxWidth: 32,
            itemStyle: { color: "#D97706", borderRadius: [2, 2, 0, 0] },
            data: validItems.map((i) => i.value?.accounting_margin_wedge_pp ?? null),
          },
        ],
      };
    }

    return {
      animation: false,
      grid: {
        top: 34,
        right: 16,
        bottom: 28,
        left: 12,
        containLabel: true,
      },
      legend: {
        top: 4,
        left: 4,
        textStyle: { color: "#475569", fontSize: 11 },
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
          const item = validItems[idx];
          if (!item?.value) return "";
          const v = item.value;
          return (
            `<div style="font-weight:600;margin-bottom:4px;">${formatPeriodShort(item.period)} (${item.period})</div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Post-Ind AS 116 Margin</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatPercent(v.post_indas116_margin_pct)}</span></div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Pre-Ind AS 116 Cash Margin</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatPercent(v.pre_indas116_cash_margin_pct)}</span></div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;border-top:1px solid #E2E8F0;margin-top:4px;padding-top:3px;color:#B45309;"><span>Accounting Wedge</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatPpChange(v.accounting_margin_wedge_pp)}</span></div>`
          );
        },
      },
      xAxis: {
        type: "category",
        data: periods,
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          formatter: (v: string) => formatPeriodShort(v),
        },
      },
      yAxis: {
        type: "value",
        min: 0,
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
          formatter: (v: number) => `${v}%`,
        },
      },
      series: [
        {
          name: "Post-Ind AS 116 Reported (%)",
          type: "bar",
          barMaxWidth: 20,
          itemStyle: { color: "#1D4ED8", borderRadius: [2, 2, 0, 0] },
          data: validItems.map((i) => i.value?.post_indas116_margin_pct ?? null),
        },
        {
          name: "Pre-Ind AS 116 Cash (%)",
          type: "bar",
          barMaxWidth: 20,
          itemStyle: { color: "#0F766E", borderRadius: [2, 2, 0, 0] },
          data: validItems.map((i) => i.value?.pre_indas116_cash_margin_pct ?? null),
        },
      ],
    };
  }, [validItems, leftView]);

  const rupeeOption = useMemo<EChartsOption>(() => {
    const periods = validItems.map((i) => i.period);
    return {
      animation: false,
      grid: {
        top: 34,
        right: 16,
        bottom: 28,
        left: 12,
        containLabel: true,
      },
      legend: {
        top: 4,
        left: 4,
        textStyle: { color: "#475569", fontSize: 11 },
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
          const item = validItems[idx];
          if (!item?.value) return "";
          const v = item.value;
          return (
            `<div style="font-weight:600;margin-bottom:4px;">${formatPeriodShort(item.period)} (${item.period})</div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Pre-Ind AS 116 Cash EBITDA</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatInrCrore(v.pre_indas116_cash_ebitda_cr, 0)}</span></div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Implied Lease Adjustment</span><span style="font-family:var(--font-mono),monospace;font-weight:600;color:#B45309;">+${formatInrCrore(v.implied_lease_adjustment_cr, 0)}</span></div>` +
            `<div style="display:flex;justify-content:space-between;gap:14px;border-top:1px solid #E2E8F0;margin-top:4px;padding-top:3px;"><span>Post-Ind AS 116 EBITDA</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatInrCrore(v.post_indas116_ebitda_cr, 0)}</span></div>`
          );
        },
      },
      xAxis: {
        type: "category",
        data: periods,
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          formatter: (v: string) => formatPeriodShort(v),
        },
      },
      yAxis: {
        type: "value",
        min: 0,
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
          name: "Pre-Ind AS 116 Cash EBITDA (INR Cr)",
          type: "bar",
          stack: "ebitda_reclass",
          barMaxWidth: 28,
          itemStyle: { color: "#0F766E" },
          data: validItems.map((i) => i.value?.pre_indas116_cash_ebitda_cr ?? null),
        },
        {
          name: "Implied Lease Adjustment (INR Cr)",
          type: "bar",
          stack: "ebitda_reclass",
          barMaxWidth: 28,
          itemStyle: { color: "#F59E0B", borderRadius: [2, 2, 0, 0] },
          data: validItems.map((i) => i.value?.implied_lease_adjustment_cr ?? null),
        },
      ],
    };
  }, [validItems]);

  if (validItems.length === 0) {
    const diag = response.diagnostics?.[0];
    return (
      <div className={cn("space-y-3", className)}>
        <StateBanner
          variant={
            response.status === "blocked" ? "blocked" : "insufficient_data"
          }
          title={`${getCompanyName(response.company_id)} — Ind AS 116 Cash EBITDA Reconciliation Not Available`}
          code={diag?.code ?? response.status.toUpperCase()}
          message={
            diag?.message ??
            `${getCompanyName(response.company_id)} does not disclose standalone Pre-Ind AS 116 Cash EBITDA series under scope_group='pre_indas116_cash'. Only Vodafone Idea publishes explicit Cash EBITDA reconciliations alongside Ind AS 116 reported results.`
          }
        />
        <DiagnosticsPanel
          diagnostics={response.diagnostics}
          limitations={response.limitations}
          defaultExpanded={false}
        />
      </div>
    );
  }

  return (
    <div className={cn("space-y-3", className)}>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="rounded border border-[#E2E8F0] bg-white p-3">
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-xs font-semibold text-[#0F172A]">
              {leftView === "margins"
                ? "Post-Ind AS 116 vs. Pre-Ind AS 116 Margin (%)"
                : "Accounting Margin Wedge (pp)"}
            </h4>
            <div className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setLeftView("margins")}
                className={cn(
                  "cursor-pointer rounded-sm px-2 py-0.5 font-medium transition-colors",
                  leftView === "margins"
                    ? "bg-white text-[#0F172A] shadow-xs"
                    : "text-[#475569] hover:text-[#0F172A]",
                )}
              >
                Margins (%)
              </button>
              <button
                type="button"
                onClick={() => setLeftView("wedge")}
                className={cn(
                  "cursor-pointer rounded-sm px-2 py-0.5 font-medium transition-colors",
                  leftView === "wedge"
                    ? "bg-white text-[#0F172A] shadow-xs"
                    : "text-[#475569] hover:text-[#0F172A]",
                )}
              >
                Wedge (pp)
              </button>
            </div>
          </div>
          <EChart
            option={marginOption}
            height={height}
            ariaLabel="Ind AS 116 margin and wedge chart"
          />
        </div>

        <div className="rounded border border-[#E2E8F0] bg-white p-3">
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-xs font-semibold text-[#0F172A]">
              Cash EBITDA + Implied Lease Reclassification (INR Cr)
            </h4>
            <span className="font-mono text-[10px] text-[#475569]">
              Pre-Ind AS 116 + Lease = Post-Ind AS 116
            </span>
          </div>
          <EChart
            option={rupeeOption}
            height={height}
            ariaLabel="Implied lease reclassification INR Cr chart"
          />
        </div>
      </div>

      {/* Compact quarterly reconciliation strip */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {validItems.map((item) => (
          <div
            key={item.period}
            className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2 text-[11px]"
          >
            <div className="font-mono text-[10px] font-semibold text-[#475569]">
              {formatPeriodShort(item.period)}
            </div>
            <div className="mt-0.5 font-mono font-semibold text-amber-800 tabular-nums">
              {formatPpChange(item.value?.accounting_margin_wedge_pp)}
            </div>
            <div className="font-mono text-[10px] text-[#475569] tabular-nums">
              Lease: {formatInrCrore(item.value?.implied_lease_adjustment_cr, 0)}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
