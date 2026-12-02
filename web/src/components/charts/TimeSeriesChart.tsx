"use client";

import { useMemo } from "react";
import type { ECElementEvent, EChartsOption, SeriesOption } from "echarts";
import type {
  AnomalyDetectionModel,
  GrowthObservationModel,
  IndexedPointModel,
  MovingAveragePointModel,
} from "@/lib/api/types";
import { getCompanyColor, getCompanyName } from "@/lib/constants";
import {
  formatMetricValue,
  formatPctChange,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { EChart } from "./EChart";

export interface TimeSeriesPointInput {
  period: string;
  periodSeq?: number;
  value: number | null;
  qoqPct?: number | null;
  qoqPp?: number | null;
  yoyPct?: number | null;
  yoyPp?: number | null;
  status?: string;
}

export interface TimeSeriesLineInput {
  id: string;
  label: string;
  companyId?: string;
  reportingScope?: string;
  color?: string;
  dashed?: boolean;
  points: TimeSeriesPointInput[];
}

export interface TimeSeriesChartProps {
  series: TimeSeriesLineInput[];
  calendar: ReadonlyArray<{ period_id: string }>;
  unit: string;
  currency?: string;
  isIndexed?: boolean;
  chartType?: "line" | "bar";
  movingAveragePoints?: Array<{
    period: string;
    value: number | null;
    label?: string;
  }>;
  anomalies?: AnomalyDetectionModel[];
  height?: number;
  ariaLabel?: string;
  className?: string;
  onPointClick?: (point: {
    companyId?: string;
    reportingScope?: string;
    period: string;
  }) => void;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function buildTimeSeriesFromGrowth(
  observations: GrowthObservationModel[],
  options?: {
    companyIdsFilter?: string[];
  },
): TimeSeriesLineInput[] {
  const filterSet =
    options?.companyIdsFilter && options.companyIdsFilter.length > 0
      ? new Set(options.companyIdsFilter)
      : null;

  const grouped = new Map<
    string,
    {
      companyId: string;
      reportingScope: string;
      points: TimeSeriesPointInput[];
    }
  >();

  for (const obs of observations) {
    if (filterSet && !filterSet.has(obs.company_id)) continue;
    const key = `${obs.company_id}::${obs.reporting_scope}`;
    let entry = grouped.get(key);
    if (!entry) {
      entry = {
        companyId: obs.company_id,
        reportingScope: obs.reporting_scope,
        points: [],
      };
      grouped.set(key, entry);
    }
    entry.points.push({
      period: obs.period,
      periodSeq: obs.period_seq,
      value: obs.value ?? null,
      qoqPct: obs.qoq_pct ?? null,
      qoqPp: obs.qoq_pp_change ?? null,
      yoyPct: obs.yoy_pct ?? null,
      yoyPp: obs.yoy_pp_change ?? null,
      status: obs.status,
    });
  }

  const multipleScopes =
    new Set(Array.from(grouped.values()).map((g) => g.companyId)).size <
    grouped.size;

  return Array.from(grouped.entries()).map(([key, item]) => {
    item.points.sort((a, b) =>
      a.periodSeq !== undefined && b.periodSeq !== undefined
        ? a.periodSeq - b.periodSeq
        : a.period.localeCompare(b.period),
    );
    const baseName = getCompanyName(item.companyId);
    return {
      id: key,
      label: multipleScopes
        ? `${baseName} (${item.reportingScope})`
        : baseName,
      companyId: item.companyId,
      reportingScope: item.reportingScope,
      color: getCompanyColor(item.companyId),
      points: item.points,
    };
  });
}

export function buildTimeSeriesFromIndexed(
  indexedPoints: IndexedPointModel[],
  options?: {
    companyIdsFilter?: string[];
  },
): TimeSeriesLineInput[] {
  const filterSet =
    options?.companyIdsFilter && options.companyIdsFilter.length > 0
      ? new Set(options.companyIdsFilter)
      : null;

  const grouped = new Map<
    string,
    {
      companyId: string;
      reportingScope: string;
      points: TimeSeriesPointInput[];
    }
  >();

  for (const pt of indexedPoints) {
    if (filterSet && !filterSet.has(pt.company_id)) continue;
    const key = `${pt.company_id}::${pt.reporting_scope}`;
    let entry = grouped.get(key);
    if (!entry) {
      entry = {
        companyId: pt.company_id,
        reportingScope: pt.reporting_scope,
        points: [],
      };
      grouped.set(key, entry);
    }
    entry.points.push({
      period: pt.period,
      value: pt.indexed_value ?? null,
      status: pt.status,
    });
  }

  const multipleScopes =
    new Set(Array.from(grouped.values()).map((g) => g.companyId)).size <
    grouped.size;

  return Array.from(grouped.entries()).map(([key, item]) => {
    item.points.sort((a, b) => a.period.localeCompare(b.period));
    const baseName = getCompanyName(item.companyId);
    return {
      id: key,
      label: multipleScopes
        ? `${baseName} (${item.reportingScope})`
        : baseName,
      companyId: item.companyId,
      reportingScope: item.reportingScope,
      color: getCompanyColor(item.companyId),
      points: item.points,
    };
  });
}

export function buildMovingAverageOverlay(
  maPoints: MovingAveragePointModel[],
  label = "4Q Trailing MA",
): Array<{ period: string; value: number | null; label: string }> {
  return [...maPoints]
    .sort((a, b) => a.period_seq - b.period_seq)
    .map((pt) => ({
      period: pt.period,
      value: pt.moving_average ?? null,
      label,
    }));
}

export function TimeSeriesChart({
  series,
  calendar,
  unit,
  isIndexed = false,
  chartType = "line",
  movingAveragePoints,
  anomalies,
  height = 300,
  ariaLabel = "Historical time-series chart",
  className,
  onPointClick,
}: TimeSeriesChartProps) {
  const effectiveUnit = isIndexed ? "INDEX_100" : unit;
  const isLevelPctUnit =
    !isIndexed &&
    (unit.toUpperCase() === "PERCENT" || unit.toUpperCase() === "PERCENTAGE_POINTS");

  const sortedPeriods = useMemo(() => {
    const seqLookup = new Map<string, number>();
    const periodSet = new Set(calendar.map((quarter) => quarter.period_id));
    for (const s of series) {
      for (const p of s.points) {
        periodSet.add(p.period);
        if (p.periodSeq !== undefined && !seqLookup.has(p.period)) {
          seqLookup.set(p.period, p.periodSeq);
        }
      }
    }
    for (const ma of movingAveragePoints ?? []) {
      periodSet.add(ma.period);
    }
    return Array.from(periodSet).sort((a, b) => {
      const sa = seqLookup.get(a);
      const sb = seqLookup.get(b);
      if (sa !== undefined && sb !== undefined) return sa - sb;
      return a.localeCompare(b);
    });
  }, [calendar, series, movingAveragePoints]);

  const option = useMemo<EChartsOption>(() => {
    const pointBySeriesAndPeriod = new Map<
      string,
      Map<string, TimeSeriesPointInput>
    >();
    const anomalyByPeriod = new Map<string, AnomalyDetectionModel[]>();
    for (const anom of anomalies ?? []) {
      const list = anomalyByPeriod.get(anom.period) ?? [];
      list.push(anom);
      anomalyByPeriod.set(anom.period, list);
    }

    const echartsSeries: SeriesOption[] = series.map((s) => {
      const map = new Map<string, TimeSeriesPointInput>();
      for (const pt of s.points) {
        map.set(pt.period, pt);
      }
      pointBySeriesAndPeriod.set(s.id, map);

      const color = s.color ?? getCompanyColor(s.companyId);
      const dataValues = sortedPeriods.map((period) => {
        const pt = map.get(period);
        return pt?.value !== undefined && pt.value !== null && Number.isFinite(pt.value)
          ? pt.value
          : null;
      });

      if (chartType === "bar") {
        return {
          name: s.label,
          type: "bar",
          data: dataValues,
          barMaxWidth: 24,
          itemStyle: {
            color,
            borderRadius: [2, 2, 0, 0],
          },
          emphasis: {
            focus: "series",
          },
        };
      }

      const markPointData =
        anomalies && anomalies.length > 0
          ? anomalies
              .filter(
                (a) =>
                  (!s.companyId || a.company_id === s.companyId) &&
                  (!s.reportingScope || a.reporting_scope === s.reportingScope),
              )
              .map((a) => ({
                name: "Flagged",
                coord: [a.period, a.value],
                value: "!",
                itemStyle: { color: "#D97706" },
              }))
          : [];

      return {
        name: s.label,
        type: "line",
        data: dataValues,
        connectNulls: false,
        showSymbol: true,
        symbol: "circle",
        symbolSize: 6,
        lineStyle: {
          width: 2,
          color,
          type: s.dashed ? "dashed" : "solid",
        },
        itemStyle: {
          color,
        },
        emphasis: {
          focus: "series",
        },
        ...(markPointData.length > 0
          ? {
              markPoint: {
                symbol: "pin",
                symbolSize: 22,
                label: { fontSize: 10, fontWeight: "bold", color: "#FFFFFF" },
                data: markPointData,
              },
            }
          : {}),
      };
    });

    if (movingAveragePoints && movingAveragePoints.length > 0 && !isIndexed) {
      const maMap = new Map<string, number | null>();
      let maLabel = "Trailing MA";
      for (const pt of movingAveragePoints) {
        maMap.set(pt.period, pt.value);
        if (pt.label) maLabel = pt.label;
      }
      echartsSeries.push({
        name: maLabel,
        type: "line",
        data: sortedPeriods.map((p) => maMap.get(p) ?? null),
        connectNulls: false,
        showSymbol: false,
        lineStyle: {
          width: 1.75,
          type: "dashed",
          color: "#0F172A",
        },
        itemStyle: {
          color: "#0F172A",
        },
      });
    }

    return {
      animation: false,
      grid: {
        top: 38,
        right: 16,
        bottom: 30,
        left: 16,
        containLabel: true,
      },
      legend: {
        top: 4,
        left: 8,
        type: "scroll",
        itemWidth: 12,
        itemHeight: 8,
        textStyle: {
          color: "#475569",
          fontSize: 11,
        },
      },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#FFFFFF",
        borderColor: "#E2E8F0",
        borderWidth: 1,
        padding: [8, 10],
        textStyle: {
          color: "#0F172A",
          fontSize: 11,
        },
        formatter: (rawParams) => {
          const params = Array.isArray(rawParams) ? rawParams : [rawParams];
          const first = params[0] as
            | { axisValue?: unknown; name?: unknown }
            | undefined;
          const periodId = String(first?.axisValue ?? first?.name ?? "");
          const lines: string[] = [
            `<div style="font-weight:600;margin-bottom:4px;font-family:var(--font-mono),monospace;">${escapeHtml(formatPeriodShort(periodId))} <span style="color:#64748B;font-weight:400;">(${escapeHtml(periodId)})</span></div>`,
          ];

          for (const s of series) {
            const pt = pointBySeriesAndPeriod.get(s.id)?.get(periodId);
            const val = pt?.value ?? null;
            const formatted =
              val === null
                ? `<span style="color:#94A3B8;">Missing / N/A</span>`
                : formatMetricValue(val, effectiveUnit);
            const deltaPieces: string[] = [];
            if (!isIndexed && pt) {
              if (isLevelPctUnit) {
                if (pt.qoqPp !== null && pt.qoqPp !== undefined) {
                  deltaPieces.push(`QoQ ${formatPpChange(pt.qoqPp)}`);
                }
                if (pt.yoyPp !== null && pt.yoyPp !== undefined) {
                  deltaPieces.push(`YoY ${formatPpChange(pt.yoyPp)}`);
                }
              } else {
                if (pt.qoqPct !== null && pt.qoqPct !== undefined) {
                  deltaPieces.push(`QoQ ${formatPctChange(pt.qoqPct)}`);
                }
                if (pt.yoyPct !== null && pt.yoyPct !== undefined) {
                  deltaPieces.push(`YoY ${formatPctChange(pt.yoyPct)}`);
                }
              }
            }
            const dotColor = s.color ?? getCompanyColor(s.companyId);
            const scopeNote = s.reportingScope
              ? `<span style="color:#64748B;font-size:10px;"> [${escapeHtml(s.reportingScope)}]</span>`
              : "";
            const deltaHtml =
              deltaPieces.length > 0
                ? `<div style="padding-left:14px;color:#475569;font-size:10px;font-family:var(--font-mono),monospace;">${escapeHtml(deltaPieces.join(" · "))}</div>`
                : "";

            lines.push(
              `<div style="margin-top:3px;">` +
                `<div style="display:flex;justify-content:space-between;gap:14px;align-items:center;">` +
                `<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${dotColor};margin-right:6px;"></span>${escapeHtml(s.label)}${scopeNote}</span>` +
                `<span style="font-weight:600;font-family:var(--font-mono),monospace;">${formatted}</span>` +
                `</div>${deltaHtml}</div>`,
            );
          }

          if (movingAveragePoints && movingAveragePoints.length > 0 && !isIndexed) {
            const maPt = movingAveragePoints.find((m) => m.period === periodId);
            if (maPt) {
              lines.push(
                `<div style="margin-top:4px;border-top:1px solid #E2E8F0;padding-top:3px;display:flex;justify-content:space-between;gap:14px;">` +
                  `<span style="color:#475569;">${escapeHtml(maPt.label ?? "Trailing MA")}</span>` +
                  `<span style="font-weight:600;font-family:var(--font-mono),monospace;">${escapeHtml(formatMetricValue(maPt.value, effectiveUnit))}</span>` +
                  `</div>`,
              );
            }
          }

          const periodAnoms = anomalyByPeriod.get(periodId);
          if (periodAnoms && periodAnoms.length > 0) {
            for (const a of periodAnoms) {
              lines.push(
                `<div style="margin-top:4px;color:#B45309;font-size:10px;">Flagged observation: ${escapeHtml(a.reason_flags.join(", "))}</div>`,
              );
            }
          }

          return lines.join("");
        },
      },
      xAxis: {
        type: "category",
        data: sortedPeriods,
        boundaryGap: chartType === "bar",
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          formatter: (val: string) => formatPeriodShort(val),
        },
      },
      yAxis: {
        type: "value",
        scale: !isIndexed && chartType === "line",
        splitLine: {
          lineStyle: { color: "#E2E8F0", type: "dashed" },
        },
        axisLabel: {
          color: "#475569",
          fontSize: 10,
          fontFamily: "var(--font-mono), monospace",
          formatter: (val: number) => {
            if (isIndexed) return String(Math.round(val));
            return formatMetricValue(val, effectiveUnit, { decimals: 0 });
          },
        },
      },
      series: echartsSeries,
    };
  }, [
    series,
    sortedPeriods,
    effectiveUnit,
    isIndexed,
    isLevelPctUnit,
    chartType,
    movingAveragePoints,
    anomalies,
  ]);

  const handleChartClick = (params: ECElementEvent) => {
    if (!onPointClick) return;
    const period =
      typeof params.name === "string" && params.name
        ? params.name
        : sortedPeriods[params.dataIndex] ?? "";
    if (!period) return;
    const matchedSeries =
      typeof params.seriesIndex === "number" ? series[params.seriesIndex] : undefined;
    onPointClick({
      companyId: matchedSeries?.companyId,
      reportingScope: matchedSeries?.reportingScope,
      period,
    });
  };

  return (
    <EChart
      option={option}
      height={height}
      ariaLabel={ariaLabel}
      className={className}
      onChartClick={onPointClick ? handleChartClick : undefined}
    />
  );
}
