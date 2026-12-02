"use client";

import { useMemo } from "react";
import type { EChartsOption, SeriesOption } from "echarts";
import { EChart } from "@/components/charts/EChart";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { AnalystChartSpecModel } from "@/lib/api/types";
import { getCompanyColor } from "@/lib/constants";
import { formatMetricValue, formatPeriodShort } from "@/lib/format";

export interface AnalystChartCardProps {
  chart: AnalystChartSpecModel;
  height?: number;
}

export function AnalystChartCard({
  chart,
  height = 270,
}: AnalystChartCardProps) {
  const option: EChartsOption = useMemo(() => {
    const chartSeries = chart.series ?? [];
    const periods = chart.periods ?? [];
    const firstSeriesPoints = chartSeries[0]?.points ?? [];
    const xCategories =
      periods.length > 0 && periods.length >= firstSeriesPoints.length
        ? periods
        : firstSeriesPoints.map((pt) => pt.period);

    const seriesOptions: SeriesOption[] = chartSeries.map((s, idx) => {
      const sPoints = s.points ?? [];
      const pointMap = new Map<string, (typeof sPoints)[number]>();
      for (const pt of sPoints) {
        pointMap.set(pt.period, pt);
      }
      const isBar = chart.chart_type === "bar";
      const fallbackColor = idx === 0 ? "#1D4ED8" : idx === 1 ? "#0F766E" : "#D97706";
      const baseColor = s.company_id ? getCompanyColor(s.company_id) : fallbackColor;

      if (isBar) {
        return {
          name: s.label,
          type: "bar",
          barMaxWidth: 42,
          data: xCategories.map((cat) => {
            const pt = pointMap.get(cat);
            const ptColor = pt?.company_id
              ? getCompanyColor(pt.company_id)
              : baseColor;
            return {
              value: pt?.value ?? null,
              itemStyle: { color: ptColor, borderRadius: [3, 3, 0, 0] },
            };
          }),
        };
      }

      return {
        name: s.label,
        type: "line",
        smooth: false,
        symbol: "circle",
        symbolSize: 6,
        lineStyle: { width: 2, color: baseColor },
        itemStyle: { color: baseColor },
        data: xCategories.map((cat) => pointMap.get(cat)?.value ?? null),
      };
    });

    return {
      animation: false,
      grid: { left: 56, right: 20, top: 38, bottom: 36, containLabel: true },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#FFFFFF",
        borderColor: "#CBD5E1",
        borderWidth: 1,
        textStyle: { color: "#0F172A", fontSize: 12 },
        valueFormatter: (val) => {
          if (typeof val !== "number" || !Number.isFinite(val)) return "—";
          return formatMetricValue(val, chart.unit);
        },
      },
      legend:
        chartSeries.length > 1
          ? {
              top: 4,
              left: 0,
              textStyle: { color: "#475569", fontSize: 11 },
              itemWidth: 12,
              itemHeight: 8,
            }
          : undefined,
      xAxis: {
        type: "category",
        data: xCategories.map((x) =>
          /^\d{4}-Q[1-4]$/.test(x) ? formatPeriodShort(x) : x,
        ),
        axisLine: { lineStyle: { color: "#CBD5E1" } },
        axisLabel: { color: "#475569", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitLine: { lineStyle: { color: "#F1F5F9" } },
        axisLabel: {
          color: "#475569",
          fontSize: 11,
          formatter: (val: number) => formatMetricValue(val, chart.unit),
        },
      },
      series: seriesOptions,
    };
  }, [chart]);

  return (
    <Card className="border-[#E2E8F0] bg-white shadow-none">
      <CardHeader className="pb-2 pt-3.5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <CardTitle className="text-xs font-semibold uppercase tracking-wider text-[#0F172A]">
            {chart.title}
          </CardTitle>
          {chart.subtitle ? (
            <span className="font-mono text-[11px] text-[#64748B]">
              {chart.subtitle}
            </span>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="pt-0 pb-3">
        <EChart option={option} height={height} ariaLabel={chart.title} />
      </CardContent>
    </Card>
  );
}
