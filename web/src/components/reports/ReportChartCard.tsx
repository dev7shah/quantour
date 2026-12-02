"use client";

import { useMemo } from "react";
import type { EChartsOption, SeriesOption } from "echarts";
import { EChart } from "@/components/charts/EChart";
import type { ReportChartSpecModel } from "@/lib/api/types";
import { getCompanyColor } from "@/lib/constants";

export interface ReportChartCardProps {
  chart: ReportChartSpecModel;
  height?: number;
}

export function ReportChartCard({ chart, height = 270 }: ReportChartCardProps) {
  const option: EChartsOption = useMemo(() => {
    const categories = chart.categories ?? [];
    const series = chart.series ?? [];
    const palette = ["#1D4ED8", "#DC2626", "#D97706", "#0F766E", "#64748B"];

    const echartsSeries: SeriesOption[] = series.map((s, idx) => {
      const color = s.color ?? (s.company_id ? getCompanyColor(s.company_id) : palette[idx % palette.length]);
      if (chart.chart_type === "line" || chart.chart_type === "hhi_band") {
        return {
          name: s.name,
          type: "line",
          smooth: false,
          symbol: "circle",
          symbolSize: 7,
          connectNulls: false,
          itemStyle: { color },
          lineStyle: {
            width: 2.2,
            color,
            type: chart.chart_type === "hhi_band" && idx === 1 ? "dashed" : "solid",
          },
          data: s.data ?? [],
        };
      }
      return {
        name: s.name,
        type: "bar",
        barMaxWidth: 36,
        stack: chart.chart_type === "stacked_bar" ? "total" : undefined,
        itemStyle: { color, borderRadius: [3, 3, 0, 0] },
        data: s.data ?? [],
      };
    });

    return {
      animationDuration: 300,
      grid: { top: 38, right: 20, bottom: 42, left: 60 },
      tooltip: { trigger: "axis" },
      legend: {
        top: 4,
        left: 0,
        textStyle: { color: "#334155", fontSize: 11 },
      },
      xAxis: {
        type: "category",
        data: categories,
        axisLabel: { color: "#475569", fontSize: 11 },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
      },
      yAxis: {
        type: "value",
        name: chart.y_label || chart.unit || "",
        nameTextStyle: { color: "#64748B", fontSize: 10 },
        axisLabel: { color: "#475569", fontSize: 11 },
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
      },
      series: echartsSeries,
    };
  }, [chart]);

  return (
    <div className="print-avoid-break rounded-md border border-[#E2E8F0] bg-white p-4">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h4 className="text-xs font-semibold text-[#0F172A]">{chart.title}</h4>
          {chart.subtitle ? (
            <p className="text-[11px] text-[#475569]">{chart.subtitle}</p>
          ) : null}
        </div>
        {chart.scope_note ? (
          <span className="rounded border border-[#E2E8F0] bg-slate-50 px-2 py-0.5 font-mono text-[10px] text-[#475569]">
            {chart.scope_note}
          </span>
        ) : null}
      </div>
      <EChart option={option} height={height} ariaLabel={chart.title} />
    </div>
  );
}
