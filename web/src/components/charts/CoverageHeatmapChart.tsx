"use client";

import { useMemo, useState } from "react";
import type { ECElementEvent, EChartsOption } from "echarts";
import type {
  BenchmarkMatrixResponse,
  CoverageCellModel,
} from "@/lib/api/types";
import {
  COMPANY_SHORT_NAMES,
  COVERAGE_STATUS_STYLES,
  getCompanyName,
} from "@/lib/constants";
import { formatMetricValue, formatPeriodShort } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EChart } from "./EChart";

const COVERAGE_STATUS_COLORS: Record<string, string> = {
  valid: "#10B981",
  quarantined: "#F59E0B",
  missing_not_applicable: "#CBD5E1",
  missing_unknown_not_disclosed: "#F43F5E",
  unrecorded_gap: "#E2E8F0",
};

// ECharts requires a visual map. Cell colours and financial values are supplied
// separately so unavailable observations can still render their status labels.
const CELL_VISUAL_MAP: NonNullable<EChartsOption["visualMap"]> = {
  type: "continuous",
  show: false,
  dimension: 2,
  min: 0,
  max: 1,
  inRange: { opacity: 1 },
};

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// ---------------------------------------------------------------------------
// 1. CoverageHeatmapChart (Data Integrity & Coverage Matrix)
// ---------------------------------------------------------------------------

export interface CoverageHeatmapChartProps {
  cells: CoverageCellModel[];
  title?: string;
  height?: number;
  onCellClick?: (cell: CoverageCellModel) => void;
  className?: string;
}

export function CoverageHeatmapChart({
  cells,
  title,
  height,
  onCellClick,
  className,
}: CoverageHeatmapChartProps) {
  const { xPeriods, yKeys, cellLookup, resolvedHeight } = useMemo(() => {
    const periodSeq = new Map<string, number>();
    const rowMap = new Map<string, string>();
    const lookup = new Map<string, CoverageCellModel>();

    for (const cell of cells) {
      if (!periodSeq.has(cell.period_id)) {
        periodSeq.set(cell.period_id, cell.period_seq);
      }
      const rowKey = `${cell.company_id}::${cell.reporting_scope}::${cell.metric_id}`;
      if (!rowMap.has(rowKey)) {
        const compShort =
          COMPANY_SHORT_NAMES[cell.company_id] ?? cell.company_name;
        rowMap.set(
          rowKey,
          `${compShort} · ${cell.reporting_scope} · ${cell.metric_id}`,
        );
      }
      lookup.set(`${rowKey}@@${cell.period_id}`, cell);
    }

    const sortedPeriods = Array.from(periodSeq.keys()).sort(
      (a, b) => (periodSeq.get(a) ?? 0) - (periodSeq.get(b) ?? 0),
    );
    const sortedRows = Array.from(rowMap.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([key, label]) => ({ key, label }));

    const autoHeight = Math.max(260, sortedRows.length * 24 + 90);

    return {
      xPeriods: sortedPeriods,
      yKeys: sortedRows,
      cellLookup: lookup,
      resolvedHeight: height ?? autoHeight,
    };
  }, [cells, height]);

  const option = useMemo<EChartsOption>(() => {
    const seriesData: Array<{
      value: [number, number, number];
      cell?: CoverageCellModel;
      itemStyle: { color: string; borderColor: string; borderWidth: number };
    }> = [];

    for (let yIdx = 0; yIdx < yKeys.length; yIdx += 1) {
      const row = yKeys[yIdx];
      if (!row) continue;
      for (let xIdx = 0; xIdx < xPeriods.length; xIdx += 1) {
        const periodId = xPeriods[xIdx];
        if (!periodId) continue;
        const cell = cellLookup.get(`${row.key}@@${periodId}`);
        const status = cell?.coverage_status ?? "unrecorded_gap";
        const color = COVERAGE_STATUS_COLORS[status] ?? "#E2E8F0";
        seriesData.push({
          value: [xIdx, yIdx, 1],
          cell,
          itemStyle: {
            color,
            borderColor: "#FFFFFF",
            borderWidth: 2,
          },
        });
      }
    }

    return {
      animation: false,
      visualMap: CELL_VISUAL_MAP,
      grid: {
        top: 14,
        right: 14,
        bottom: 34,
        left: 12,
        containLabel: true,
      },
      tooltip: {
        position: "top",
        backgroundColor: "#FFFFFF",
        borderColor: "#E2E8F0",
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: "#0F172A", fontSize: 11 },
        formatter: (raw) => {
          const param = Array.isArray(raw) ? raw[0] : raw;
          const datum = param?.data as
            | { cell?: CoverageCellModel }
            | undefined;
          const cell = datum?.cell;
          if (!cell) return "No cell metadata";
          const statusMeta = COVERAGE_STATUS_STYLES[cell.coverage_status];
          return (
            `<div style="font-weight:600;margin-bottom:4px;">${escapeHtml(cell.company_name)} · ${escapeHtml(cell.metric_name)}</div>` +
            `<div style="font-family:var(--font-mono),monospace;font-size:10px;color:#475569;margin-bottom:4px;">${escapeHtml(cell.reporting_scope)} (${escapeHtml(cell.scope_group)}) · ${escapeHtml(formatPeriodShort(cell.period_id, cell.fiscal_period_code))} (${escapeHtml(cell.period_id)})</div>` +
            `<div>Status: <span style="font-weight:600;">${escapeHtml(statusMeta?.label ?? cell.coverage_status)}</span></div>` +
            `<div style="font-family:var(--font-mono),monospace;font-size:10px;margin-top:3px;">Valid: ${cell.valid_count} · Quarantined: ${cell.quarantined_count} · N/A: ${cell.missing_na_count} · Undisclosed: ${cell.missing_unknown_count}</div>` +
            (cell.null_reason_type
              ? `<div style="font-size:10px;color:#475569;margin-top:2px;">Null reason: ${escapeHtml(cell.null_reason_type)}</div>`
              : "") +
            (cell.review_reasons
              ? `<div style="font-size:10px;color:#B45309;max-width:260px;white-space:normal;margin-top:3px;">Review: ${escapeHtml(cell.review_reasons)}</div>`
              : "")
          );
        },
      },
      xAxis: {
        type: "category",
        data: xPeriods,
        splitArea: { show: false },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          formatter: (v: string) => formatPeriodShort(v),
        },
      },
      yAxis: {
        type: "category",
        data: yKeys.map((y) => y.label),
        inverse: true,
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#0F172A",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
        },
      },
      series: [
        {
          name: "Coverage",
          type: "heatmap",
          data: seriesData,
          emphasis: {
            itemStyle: {
              borderColor: "#0F172A",
              borderWidth: 2,
            },
          },
        },
      ],
    };
  }, [xPeriods, yKeys, cellLookup]);

  const handleClick = (params: ECElementEvent) => {
    if (!onCellClick) return;
    const datum = params.data as { cell?: CoverageCellModel } | undefined;
    if (datum?.cell) {
      onCellClick(datum.cell);
    }
  };

  return (
    <div
      className={cn(
        "rounded-md border border-[#E2E8F0] bg-white p-3.5",
        className,
      )}
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        {title ? (
          <h3 className="text-xs font-semibold text-[#0F172A]">{title}</h3>
        ) : (
          <h3 className="text-xs font-semibold text-[#0F172A]">
            Coverage &amp; Data Integrity Matrix
          </h3>
        )}
        <div className="flex flex-wrap items-center gap-2.5 text-[10px] text-[#475569]">
          {(
            [
              ["valid", "Valid"],
              ["quarantined", "Quarantined"],
              ["missing_not_applicable", "Not Applicable"],
              ["missing_unknown_not_disclosed", "Not Disclosed"],
              ["unrecorded_gap", "Unrecorded Gap"],
            ] as const
          ).map(([key, label]) => (
            <span key={key} className="inline-flex items-center gap-1">
              <span
                className="inline-block h-2.5 w-2.5 rounded-xs"
                style={{
                  backgroundColor: COVERAGE_STATUS_COLORS[key] ?? "#E2E8F0",
                }}
              />
              <span>{label}</span>
            </span>
          ))}
        </div>
      </div>

      {cells.length === 0 ? (
        <div className="py-10 text-center text-xs text-[#475569]">
          No coverage matrix cells matched the active filter.
        </div>
      ) : (
        <EChart
          option={option}
          height={resolvedHeight}
          ariaLabel={title ?? "Data coverage integrity heatmap"}
          onChartClick={onCellClick ? handleClick : undefined}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 2. BenchmarkHeatmapChart (Competitive Benchmarking Companies x Periods)
// ---------------------------------------------------------------------------

export interface BenchmarkHeatmapChartProps {
  matrix: BenchmarkMatrixResponse;
  companyIds?: string[];
  mode?: "value" | "rank";
  height?: number;
  className?: string;
  onCellClick?: (info: {
    companyId: string;
    periodId: string;
    reportingScope?: string;
  }) => void;
}

function interpolateCobalt(t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  // Soft institutional slate-blue (#EFF6FF) -> cobalt (#1D4ED8)
  const r = Math.round(239 + (29 - 239) * clamped);
  const g = Math.round(246 + (78 - 246) * clamped);
  const b = Math.round(255 + (216 - 255) * clamped);
  return `rgb(${r}, ${g}, ${b})`;
}

export function BenchmarkHeatmapChart({
  matrix,
  companyIds,
  mode: controlledMode,
  height = 240,
  className,
  onCellClick,
}: BenchmarkHeatmapChartProps) {
  const [internalMode, setInternalMode] = useState<"value" | "rank">("value");
  const mode = controlledMode ?? internalMode;

  const { periods, companies, option } = useMemo(() => {
    const periodItems = matrix.periods ?? [];
    const allowedCompanies =
      companyIds && companyIds.length > 0 ? new Set(companyIds) : null;

    const compSet = new Set<string>();
    for (const p of periodItems) {
      for (const r of p.rankings ?? []) {
        if (!allowedCompanies || allowedCompanies.has(r.company_id)) {
          compSet.add(r.company_id);
        }
      }
    }
    for (const c of matrix.coverage_cells ?? []) {
      if (!allowedCompanies || allowedCompanies.has(c.company_id)) {
        compSet.add(c.company_id);
      }
    }

    const defaultOrder = ["jio", "airtel", "vi", "hdfc", "icici", "axis"];
    const orderedCompanies = Array.from(compSet).sort((a, b) => {
      const ia = defaultOrder.indexOf(a);
      const ib = defaultOrder.indexOf(b);
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return a.localeCompare(b);
    });

    const coverageLookup = new Map<string, CoverageCellModel>();
    for (const c of matrix.coverage_cells ?? []) {
      coverageLookup.set(`${c.company_id}@@${c.period_id}`, c);
    }

    let minVal = Infinity;
    let maxVal = -Infinity;
    for (const p of periodItems) {
      for (const r of p.rankings ?? []) {
        if (allowedCompanies && !allowedCompanies.has(r.company_id)) continue;
        if (Number.isFinite(r.value)) {
          minVal = Math.min(minVal, r.value);
          maxVal = Math.max(maxVal, r.value);
        }
      }
    }
    const span = maxVal > minVal ? maxVal - minVal : 1;

    interface CellDatum {
      value: [number, number, number];
      companyId: string;
      periodId: string;
      reportingScope?: string;
      rank?: number;
      numericValue?: number;
      statusTag: "valid" | "Q" | "N/A" | "N/D" | "—";
      reviewReason?: string | null;
      itemStyle: { color: string; borderColor: string; borderWidth: number };
      label: { show: boolean; formatter: string; color: string; fontSize: number; fontFamily: string };
    }

    const dataPoints: CellDatum[] = [];

    for (let yIdx = 0; yIdx < orderedCompanies.length; yIdx += 1) {
      const compId = orderedCompanies[yIdx];
      if (!compId) continue;

      for (let xIdx = 0; xIdx < periodItems.length; xIdx += 1) {
        const pItem = periodItems[xIdx];
        if (!pItem) continue;
        const rankEntry = (pItem.rankings ?? []).find(
          (r) => r.company_id === compId,
        );

        if (rankEntry) {
          const t =
            mode === "rank"
              ? 1 - (rankEntry.rank - 1) / Math.max(1, orderedCompanies.length - 1)
              : (rankEntry.value - minVal) / span;
          const bg =
            mode === "rank"
              ? rankEntry.rank === 1
                ? "#059669"
                : rankEntry.rank === 2
                  ? "#3B82F6"
                  : "#CBD5E1"
              : interpolateCobalt(t);
          const textColor =
            mode === "rank"
              ? rankEntry.rank <= 2
                ? "#FFFFFF"
                : "#0F172A"
              : t > 0.55
                ? "#FFFFFF"
                : "#0F172A";

          const cellText =
            mode === "rank"
              ? `#${rankEntry.rank}`
              : formatMetricValue(rankEntry.value, matrix.unit, {
                  decimals:
                    matrix.unit === "INR_CRORE" || matrix.unit === "INR_PER_USER_MONTH"
                      ? 0
                      : 1,
                });

          dataPoints.push({
            value: [xIdx, yIdx, 1],
            companyId: compId,
            periodId: pItem.period_id,
            reportingScope: rankEntry.reporting_scope,
            rank: rankEntry.rank,
            numericValue: rankEntry.value,
            statusTag: "valid",
            itemStyle: {
              color: bg,
              borderColor: "#FFFFFF",
              borderWidth: 2,
            },
            label: {
              show: true,
              formatter: cellText,
              color: textColor,
              fontSize: 10,
              fontFamily: "var(--font-mono), monospace",
            },
          });
        } else {
          const cov = coverageLookup.get(`${compId}@@${pItem.period_id}`);
          let statusTag: CellDatum["statusTag"] = "—";
          let bg = "#F8FAFC";
          let fg = "#94A3B8";
          if (cov?.coverage_status === "quarantined") {
            statusTag = "Q";
            bg = "#FEF3C7";
            fg = "#92400E";
          } else if (cov?.coverage_status === "missing_not_applicable") {
            statusTag = "N/A";
            bg = "#F1F5F9";
            fg = "#475569";
          } else if (cov?.coverage_status === "missing_unknown_not_disclosed") {
            statusTag = "N/D";
            bg = "#FFE4E6";
            fg = "#9F1239";
          }

          dataPoints.push({
            value: [xIdx, yIdx, 1],
            companyId: compId,
            periodId: pItem.period_id,
            reportingScope: cov?.reporting_scope,
            statusTag,
            reviewReason: cov?.review_reasons,
            itemStyle: {
              color: bg,
              borderColor: "#FFFFFF",
              borderWidth: 2,
            },
            label: {
              show: true,
              formatter: statusTag,
              color: fg,
              fontSize: 10,
              fontFamily: "var(--font-mono), monospace",
            },
          });
        }
      }
    }

    const builtOption: EChartsOption = {
      animation: false,
      visualMap: CELL_VISUAL_MAP,
      grid: {
        top: 10,
        right: 12,
        bottom: 30,
        left: 12,
        containLabel: true,
      },
      tooltip: {
        position: "top",
        backgroundColor: "#FFFFFF",
        borderColor: "#E2E8F0",
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: "#0F172A", fontSize: 11 },
        formatter: (raw) => {
          const param = Array.isArray(raw) ? raw[0] : raw;
          const d = param?.data as CellDatum | undefined;
          if (!d) return "";
          const compLabel = getCompanyName(d.companyId);
          if (d.statusTag !== "valid") {
            return (
              `<div style="font-weight:600;">${escapeHtml(compLabel)} · ${escapeHtml(formatPeriodShort(d.periodId))}</div>` +
              `<div style="margin-top:2px;color:#B45309;font-family:var(--font-mono),monospace;">Status: ${escapeHtml(d.statusTag)}</div>` +
              (d.reviewReason
                ? `<div style="margin-top:3px;font-size:10px;color:#475569;max-width:240px;white-space:normal;">${escapeHtml(d.reviewReason)}</div>`
                : "")
            );
          }
          return (
            `<div style="font-weight:600;margin-bottom:3px;">${escapeHtml(compLabel)} · ${escapeHtml(formatPeriodShort(d.periodId))}</div>` +
            `<div style="font-family:var(--font-mono),monospace;">Value: <strong>${escapeHtml(formatMetricValue(d.numericValue, matrix.unit))}</strong></div>` +
            `<div style="font-family:var(--font-mono),monospace;">Rank: <strong>#${d.rank ?? "—"}</strong></div>` +
            (d.reportingScope
              ? `<div style="font-size:10px;color:#64748B;margin-top:2px;">Scope: ${escapeHtml(d.reportingScope)}</div>`
              : "")
          );
        },
      },
      xAxis: {
        type: "category",
        data: periodItems.map((p) => p.period_id),
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          formatter: (v: string) => formatPeriodShort(v),
        },
      },
      yAxis: {
        type: "category",
        data: orderedCompanies.map((c) => getCompanyName(c)),
        inverse: true,
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#0F172A",
          fontSize: 11,
          fontWeight: 500,
        },
      },
      series: [
        {
          name: matrix.metric_id,
          type: "heatmap",
          data: dataPoints,
          emphasis: {
            itemStyle: {
              borderColor: "#0F172A",
              borderWidth: 2,
            },
          },
        },
      ],
    };

    return {
      periods: periodItems,
      companies: orderedCompanies,
      option: builtOption,
    };
  }, [matrix, companyIds, mode]);

  const handleClick = (params: ECElementEvent) => {
    if (!onCellClick) return;
    const d = params.data as
      | { companyId?: string; periodId?: string; reportingScope?: string }
      | undefined;
    if (d?.companyId && d?.periodId) {
      onCellClick({
        companyId: d.companyId,
        periodId: d.periodId,
        reportingScope: d.reportingScope,
      });
    }
  };

  return (
    <div className={cn("space-y-2.5", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3 text-[10px] text-[#475569]">
          <span className="inline-flex items-center gap-1">
            <span className="inline-block rounded bg-amber-100 px-1 py-0.2 font-mono font-semibold text-amber-900">
              Q
            </span>
            <span>Quarantined</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block rounded bg-slate-100 px-1 py-0.2 font-mono font-semibold text-slate-700">
              N/A
            </span>
            <span>Not Applicable</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block rounded bg-rose-100 px-1 py-0.2 font-mono font-semibold text-rose-800">
              N/D
            </span>
            <span>Not Disclosed</span>
          </span>
        </div>

        {!controlledMode ? (
          <div className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setInternalMode("value")}
              className={cn(
                "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                mode === "value"
                  ? "bg-white text-[#0F172A] shadow-xs"
                  : "text-[#475569] hover:text-[#0F172A]",
              )}
            >
              Value Heatmap
            </button>
            <button
              type="button"
              onClick={() => setInternalMode("rank")}
              className={cn(
                "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                mode === "rank"
                  ? "bg-white text-[#0F172A] shadow-xs"
                  : "text-[#475569] hover:text-[#0F172A]",
              )}
            >
              Rank Heatmap
            </button>
          </div>
        ) : null}
      </div>

      {periods.length === 0 || companies.length === 0 ? (
        <div className="py-8 text-center text-xs text-[#475569]">
          No multi-period benchmark matrix entries available.
        </div>
      ) : (
        <EChart
          option={option}
          height={height}
          ariaLabel={`Multi-period benchmark heatmap for ${matrix.metric_id}`}
          onChartClick={onCellClick ? handleClick : undefined}
        />
      )}
    </div>
  );
}
