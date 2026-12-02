"use client";

import { useMemo, useState } from "react";
import type { EChartsOption, SeriesOption } from "echarts";
import { AlertTriangle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type {
  HHIResultModel,
  MarketShareHHIResponse,
  QuarantinedShareRecordModel,
} from "@/lib/api/types";
import { COMPANY_COLORS, COMPANY_SHORT_NAMES } from "@/lib/constants";
import { formatHhi, formatPercent, formatPeriodShort } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EChart } from "./EChart";

export interface MarketShareChartProps {
  data: MarketShareHHIResponse;
  height?: number;
  className?: string;
}

type ViewMode = "both" | "share" | "hhi";

const OPERATOR_ORDER = ["jio", "airtel", "vi"] as const;

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function MarketShareChart({
  data,
  height = 310,
  className,
}: MarketShareChartProps) {
  const [viewMode, setViewMode] = useState<ViewMode>("both");

  const {
    periods,
    hhiByPeriod,
    quarantinedByPeriod,
    shareByOperatorAndPeriod,
  } = useMemo(() => {
    const seqMap = new Map<string, number>();
    const periodSet = new Set<string>();
    const hhiMap = new Map<string, HHIResultModel>();
    const qMap = new Map<string, QuarantinedShareRecordModel[]>();
    const shareMap = new Map<string, Map<string, number>>();

    for (const g of data.growth_series ?? []) {
      periodSet.add(g.period);
      if (!seqMap.has(g.period)) {
        seqMap.set(g.period, g.period_seq);
      }
      if (g.value !== null && g.value !== undefined && Number.isFinite(g.value)) {
        let opMap = shareMap.get(g.company_id);
        if (!opMap) {
          opMap = new Map<string, number>();
          shareMap.set(g.company_id, opMap);
        }
        opMap.set(g.period, g.value);
      }
    }

    for (const h of data.hhi_concentration ?? []) {
      periodSet.add(h.period);
      hhiMap.set(h.period, h);
    }

    for (const q of data.quarantined_records ?? []) {
      periodSet.add(q.period_id);
      const list = qMap.get(q.period_id) ?? [];
      list.push(q);
      qMap.set(q.period_id, list);
    }

    const sortedPeriods = Array.from(periodSet).sort((a, b) => {
      const sa = seqMap.get(a);
      const sb = seqMap.get(b);
      if (sa !== undefined && sb !== undefined) return sa - sb;
      return a.localeCompare(b);
    });

    return {
      periods: sortedPeriods,
      hhiByPeriod: hhiMap,
      quarantinedByPeriod: qMap,
      shareByOperatorAndPeriod: shareMap,
    };
  }, [data]);

  const quarantinedPeriods = useMemo(
    () =>
      periods.filter((p) => {
        const h = hhiByPeriod.get(p);
        const qList = quarantinedByPeriod.get(p);
        return Boolean(
          (qList && qList.length > 0) ||
            (h && (h.quarantined_operator_count > 0 || h.status !== "ok")),
        );
      }),
    [periods, hhiByPeriod, quarantinedByPeriod],
  );

  const shareOption = useMemo<EChartsOption>(() => {
    const quarantinedSet = new Set(quarantinedPeriods);

    const operatorSeries: SeriesOption[] = OPERATOR_ORDER.map((op) => ({
      name: COMPANY_SHORT_NAMES[op] ?? op,
      type: "bar",
      stack: "trai_share",
      barMaxWidth: 28,
      itemStyle: {
        color: COMPANY_COLORS[op] ?? "#475569",
      },
      data: periods.map((p) => {
        const val = shareByOperatorAndPeriod.get(op)?.get(p);
        return val !== undefined ? val : null;
      }),
    }));

    // Uncovered Rest of Market (~7.2%) only plotted when covered operators are complete & not quarantined
    const uncoveredSeries: SeriesOption = {
      name: "Uncovered Rest of Market (~7.2%)",
      type: "bar",
      stack: "trai_share",
      barMaxWidth: 28,
      itemStyle: {
        color: "#CBD5E1",
      },
      data: periods.map((p) => {
        if (quarantinedSet.has(p)) return null;
        const h = hhiByPeriod.get(p);
        if (!h || h.status !== "ok") return null;
        return h.uncovered_share;
      }),
      ...(quarantinedPeriods.length > 0
        ? {
            markArea: {
              silent: true,
              itemStyle: {
                color: "rgba(245, 158, 11, 0.12)",
                borderColor: "rgba(217, 119, 6, 0.45)",
                borderWidth: 1,
                borderType: "dashed",
              },
              label: {
                show: true,
                position: "insideTop",
                formatter: "Q",
                color: "#92400E",
                fontSize: 10,
                fontWeight: "bold",
              },
              data: quarantinedPeriods.map((p) => [{ xAxis: p }, { xAxis: p }]),
            },
          }
        : {}),
    };

    return {
      animation: false,
      grid: {
        top: 40,
        right: 12,
        bottom: 28,
        left: 12,
        containLabel: true,
      },
      legend: {
        top: 4,
        left: 4,
        type: "scroll",
        itemWidth: 10,
        itemHeight: 8,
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
          const first = params[0] as
            | { axisValue?: unknown; name?: unknown }
            | undefined;
          const p = String(first?.axisValue ?? first?.name ?? "");
          const h = hhiByPeriod.get(p);
          const qList = quarantinedByPeriod.get(p) ?? [];

          const lines: string[] = [
            `<div style="font-weight:600;margin-bottom:4px;font-family:var(--font-mono),monospace;">${escapeHtml(formatPeriodShort(p))} <span style="color:#64748B;font-weight:400;">(${escapeHtml(p)})</span></div>`,
          ];

          for (const op of OPERATOR_ORDER) {
            const val = shareByOperatorAndPeriod.get(op)?.get(p);
            const qRec = qList.find((q) => q.company_id === op);
            const color = COMPANY_COLORS[op] ?? "#475569";
            const label = COMPANY_SHORT_NAMES[op] ?? op;
            const text = qRec
              ? `<span style="color:#B45309;font-weight:600;">Quarantined (${formatPercent(qRec.canonical_value, 2)})</span>`
              : val !== undefined
                ? formatPercent(val, 2)
                : `<span style="color:#94A3B8;">Missing</span>`;
            lines.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;">` +
                `<span><span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${color};margin-right:6px;"></span>${escapeHtml(label)}</span>` +
                `<span style="font-family:var(--font-mono),monospace;font-weight:600;">${text}</span>` +
                `</div>`,
            );
          }

          if (h && h.status === "ok" && !quarantinedSet.has(p)) {
            lines.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;border-top:1px solid #E2E8F0;margin-top:4px;padding-top:3px;">` +
                `<span style="color:#475569;">Uncovered Rest of Market</span>` +
                `<span style="font-family:var(--font-mono),monospace;">${formatPercent(h.uncovered_share, 2)}</span>` +
                `</div>`,
            );
          }

          if (qList.length > 0) {
            lines.push(
              `<div style="margin-top:5px;border-top:1px solid #FDE68A;padding-top:4px;color:#92400E;font-size:10px;max-width:260px;white-space:normal;">Quarantined: ${escapeHtml(qList[0]?.review_reason ?? "Held from analytical totals pending review.")}</div>`,
            );
          }

          return lines.join("");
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
          formatter: (val: string) => {
            const short = formatPeriodShort(val);
            return quarantinedSet.has(val) ? `${short} [Q]` : short;
          },
        },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
          formatter: (val: number) => `${val}%`,
        },
      },
      series: [...operatorSeries, uncoveredSeries],
    };
  }, [periods, shareByOperatorAndPeriod, hhiByPeriod, quarantinedByPeriod, quarantinedPeriods]);

  const hhiOption = useMemo<EChartsOption>(() => {
    const quarantinedSet = new Set(quarantinedPeriods);
    const intervalData = periods.map((p, idx) => {
      const h = hhiByPeriod.get(p);
      if (
        !h ||
        h.status !== "ok" ||
        h.hhi_lower_bound === null ||
        h.hhi_lower_bound === undefined ||
        h.hhi_upper_bound === null ||
        h.hhi_upper_bound === undefined
      ) {
        return [idx, null, null];
      }
      return [idx, h.hhi_lower_bound, h.hhi_upper_bound];
    });

    return {
      animation: false,
      grid: {
        top: 40,
        right: 16,
        bottom: 28,
        left: 12,
        containLabel: true,
      },
      legend: {
        top: 4,
        left: 4,
        type: "scroll",
        itemWidth: 12,
        itemHeight: 8,
        textStyle: { color: "#475569", fontSize: 11 },
      },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#FFFFFF",
        borderColor: "#E2E8F0",
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: "#0F172A", fontSize: 11 },
        formatter: (rawParams) => {
          const params = Array.isArray(rawParams) ? rawParams : [rawParams];
          const first = params[0] as
            | { axisValue?: unknown; name?: unknown }
            | undefined;
          const p = String(first?.axisValue ?? first?.name ?? "");
          const h = hhiByPeriod.get(p);
          const lines: string[] = [
            `<div style="font-weight:600;margin-bottom:4px;font-family:var(--font-mono),monospace;">${escapeHtml(formatPeriodShort(p))} <span style="color:#64748B;font-weight:400;">(${escapeHtml(p)})</span></div>`,
          ];
          if (!h || h.status !== "ok") {
            const reason =
              h?.diagnostics?.[0]?.message ??
              "HHI blocked due to quarantined or insufficient share coverage.";
            lines.push(
              `<div style="color:#B45309;font-weight:600;">Status: ${escapeHtml(h?.status?.toUpperCase() ?? "BLOCKED")}</div>` +
                `<div style="color:#475569;font-size:10px;max-width:250px;white-space:normal;margin-top:3px;">${escapeHtml(reason)}</div>`,
            );
            return lines.join("");
          }

          lines.push(
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>HHI Upper Bound</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatHhi(h.hhi_upper_bound, 1)}</span></div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>HHI Lower Bound</span><span style="font-family:var(--font-mono),monospace;font-weight:600;">${formatHhi(h.hhi_lower_bound, 1)}</span></div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;border-top:1px solid #E2E8F0;margin-top:4px;padding-top:3px;"><span>Covered Share Sum</span><span style="font-family:var(--font-mono),monospace;">${formatPercent(h.covered_share_sum, 2)}</span></div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;"><span>Regime</span><span style="font-weight:600;">${escapeHtml(h.concentration_band)}</span></div>`,
          );
          return lines.join("");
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
          formatter: (val: string) => {
            const short = formatPeriodShort(val);
            return quarantinedSet.has(val) ? `${short} [B]` : short;
          },
        },
      },
      yAxis: {
        type: "value",
        min: 2200,
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
          formatter: (val: number) => formatHhi(val, 0),
        },
      },
      series: [
        {
          name: "Bounded Interval",
          type: "custom",
          silent: true,
          renderItem: (_params, api) => {
            const xVal = api.value(0);
            const lowVal = api.value(1);
            const highVal = api.value(2);
            if (
              lowVal === null ||
              lowVal === undefined ||
              lowVal === "" ||
              highVal === null ||
              highVal === undefined ||
              highVal === "" ||
              !Number.isFinite(Number(lowVal)) ||
              !Number.isFinite(Number(highVal))
            ) {
              return null;
            }
            const lowCoord = api.coord([xVal, lowVal]);
            const highCoord = api.coord([xVal, highVal]);
            const lx = lowCoord[0];
            const ly = lowCoord[1];
            const hy = highCoord[1];
            if (lx === undefined || ly === undefined || hy === undefined) {
              return null;
            }
            const width = 14;
            return {
              type: "rect",
              shape: {
                x: lx - width / 2,
                y: hy,
                width,
                height: Math.max(2, ly - hy),
              },
              style: {
                fill: "rgba(29, 78, 216, 0.16)",
                stroke: "rgba(29, 78, 216, 0.45)",
                lineWidth: 1,
              },
            };
          },
          data: intervalData,
          z: 1,
        },
        {
          name: "HHI Lower Bound",
          type: "line",
          connectNulls: false,
          showSymbol: true,
          symbolSize: 6,
          lineStyle: { color: "#0F766E", width: 2 },
          itemStyle: { color: "#0F766E" },
          data: periods.map((p) => {
            const h = hhiByPeriod.get(p);
            return h?.status === "ok" ? (h.hhi_lower_bound ?? null) : null;
          }),
          z: 3,
        },
        {
          name: "HHI Upper Bound",
          type: "line",
          connectNulls: false,
          showSymbol: true,
          symbolSize: 6,
          lineStyle: { color: "#1D4ED8", width: 2, type: "dashed" },
          itemStyle: { color: "#1D4ED8" },
          data: periods.map((p) => {
            const h = hhiByPeriod.get(p);
            return h?.status === "ok" ? (h.hhi_upper_bound ?? null) : null;
          }),
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: "#DC2626", type: "dashed", width: 1.5 },
            label: {
              formatter: "2,500 Highly Concentrated",
              position: "insideEndTop",
              color: "#DC2626",
              fontSize: 10,
              fontWeight: 600,
            },
            data: [{ yAxis: 2500 }],
          },
          ...(quarantinedPeriods.length > 0
            ? {
                markArea: {
                  silent: true,
                  itemStyle: {
                    color: "rgba(245, 158, 11, 0.12)",
                    borderColor: "rgba(217, 119, 6, 0.4)",
                    borderWidth: 1,
                    borderType: "dashed",
                  },
                  label: {
                    show: true,
                    position: "insideTop",
                    formatter: "Blocked",
                    color: "#92400E",
                    fontSize: 10,
                  },
                  data: quarantinedPeriods.map((p) => [
                    { xAxis: p },
                    { xAxis: p },
                  ]),
                },
              }
            : {}),
          z: 3,
        },
      ],
    };
  }, [periods, hhiByPeriod, quarantinedPeriods]);

  return (
    <div className={cn("space-y-3", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline" className="font-mono text-[10px]">
            TRAI Wireless Full Market (Non-Re-Normalized)
          </Badge>
          {quarantinedPeriods.length > 0 ? (
            <Badge variant="warning" className="gap-1 font-mono text-[10px]">
              <AlertTriangle className="size-3" />
              <span>
                Quarantined / Blocked: {quarantinedPeriods.join(", ")}
              </span>
            </Badge>
          ) : null}
        </div>
        <div className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
          {(
            [
              ["both", "Split View"],
              ["share", "Share Stack"],
              ["hhi", "HHI Bounds"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setViewMode(id)}
              className={cn(
                "cursor-pointer rounded-sm px-2.5 py-1 font-medium transition-colors",
                viewMode === id
                  ? "bg-white text-[#0F172A] shadow-xs"
                  : "text-[#475569] hover:text-[#0F172A]",
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div
        className={cn(
          "grid gap-4",
          viewMode === "both" ? "grid-cols-1 lg:grid-cols-2" : "grid-cols-1",
        )}
      >
        {viewMode === "both" || viewMode === "share" ? (
          <div className="rounded border border-[#E2E8F0] bg-white p-3">
            <div className="mb-1 flex items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-[#0F172A]">
                TRAI Wireless Subscriber Market Share (%)
              </h4>
              <span className="font-mono text-[10px] text-[#475569]">
                Top-3 + ~7.2% Uncovered
              </span>
            </div>
            <EChart
              option={shareOption}
              height={height}
              ariaLabel="TRAI Wireless Market Share Stacked Chart"
            />
          </div>
        ) : null}

        {viewMode === "both" || viewMode === "hhi" ? (
          <div className="rounded border border-[#E2E8F0] bg-white p-3">
            <div className="mb-1 flex items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-[#0F172A]">
                Bounded HHI Concentration Range (0–10,000)
              </h4>
              <span className="font-mono text-[10px] text-[#475569]">
                Min {data.min_covered_share}% Coverage Gate
              </span>
            </div>
            <EChart
              option={hhiOption}
              height={height}
              ariaLabel="Bounded HHI Concentration Range Chart"
            />
          </div>
        ) : null}
      </div>

      {(data.quarantined_records?.length ?? 0) > 0 ? (
        <div className="rounded border border-amber-200 bg-amber-50/50 px-3 py-2 text-[11px] text-amber-950">
          <div className="font-semibold">
            Quarantined TRAI Records (Excluded from Valid Analytics):
          </div>
          <div className="mt-1 grid gap-1 sm:grid-cols-2">
            {data.quarantined_records?.map((rec, idx) => (
              <div
                key={`${rec.period_id}-${rec.company_id}-${idx}`}
                className="flex flex-wrap items-baseline gap-1.5 font-mono text-[10px]"
              >
                <span className="font-semibold">
                  {rec.period_id} · {COMPANY_SHORT_NAMES[rec.company_id] ?? rec.company_id}
                </span>
                <span>({formatPercent(rec.canonical_value, 2)})</span>
                <span className="font-sans text-amber-900">
                  — {rec.review_reason ?? "Quarantined pending primary filing audit"}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
