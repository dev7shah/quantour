"use client";

import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { EChart } from "@/components/charts/EChart";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type {
  EvaluationCategorySummary,
  EvaluationSystemRunModel,
} from "@/lib/api/types";
import {
  formatCategoryLabel,
  formatMs,
  formatPct,
  providerKindBadge,
} from "./evalFormatters";

interface PassRateAblationChartProps {
  runs: EvaluationSystemRunModel[];
  selectedSystemId: string;
  onSelectSystem?: (systemId: string) => void;
}

export function PassRateAblationChart({
  runs,
  selectedSystemId,
  onSelectSystem,
}: PassRateAblationChartProps) {
  const option = useMemo<EChartsOption>(() => {
    const labels = runs.map((r) => `${r.system_id} (n=${r.total_cases})`);
    return {
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      legend: {
        bottom: 0,
        textStyle: { fontSize: 11, color: "#475569" },
      },
      grid: { top: 20, left: 48, right: 16, bottom: 52, containLabel: true },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: {
          fontSize: 10,
          color: "#334155",
          interval: 0,
          rotate: 16,
        },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        axisLabel: { formatter: "{value}%", fontSize: 10, color: "#475569" },
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
      },
      series: [
        {
          name: "Overall Pass %",
          type: "bar",
          barMaxWidth: 20,
          itemStyle: { color: "#1D4ED8", borderRadius: [3, 3, 0, 0] },
          data: runs.map((r) => ({
            value: Number((r.overall_pass_rate * 100).toFixed(1)),
            itemStyle:
              r.system_id === selectedSystemId
                ? { color: "#1E40AF", borderColor: "#0F172A", borderWidth: 1 }
                : { color: "#1D4ED8" },
          })),
        },
        {
          name: "Dev Split %",
          type: "bar",
          barMaxWidth: 20,
          itemStyle: { color: "#059669", borderRadius: [3, 3, 0, 0] },
          data: runs.map((r) =>
            r.dev_pass_rate !== null && r.dev_pass_rate !== undefined
              ? Number((r.dev_pass_rate * 100).toFixed(1))
              : null,
          ),
        },
        {
          name: "Held-Out Split %",
          type: "bar",
          barMaxWidth: 20,
          itemStyle: { color: "#D97706", borderRadius: [3, 3, 0, 0] },
          data: runs.map((r) =>
            r.heldout_pass_rate !== null && r.heldout_pass_rate !== undefined
              ? Number((r.heldout_pass_rate * 100).toFixed(1))
              : null,
          ),
        },
      ],
    };
  }, [runs, selectedSystemId]);

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>6-System Ablation: Overall vs Dev vs Held-Out</CardTitle>
          <Badge variant="secondary" className="text-[10px]">
            Different applicable denominators (n=19 / 56 / 68)
          </Badge>
        </div>
        <CardDescription>
          Compares baselines and ablations separately across development (n=37 max) and held-out
          disjoint splits (n=31 max). Click a bar to inspect that system below.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <EChart
          option={option}
          height={290}
          ariaLabel="6-system ablation overall versus dev versus held-out pass rates"
          onChartClick={(params) => {
            if (typeof params.dataIndex === "number") {
              const clickedRun = runs[params.dataIndex];
              if (clickedRun) {
                onSelectSystem?.(clickedRun.system_id);
              }
            }
          }}
        />
      </CardContent>
    </Card>
  );
}

interface RetrievalComparisonChartProps {
  runs: EvaluationSystemRunModel[];
}

export function RetrievalComparisonChart({
  runs,
}: RetrievalComparisonChartProps) {
  const retrievalRuns = useMemo(
    () => runs.filter((r) => (r.retrieval_applicable ?? 0) > 0),
    [runs],
  );

  const option = useMemo<EChartsOption>(() => {
    return {
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      legend: {
        bottom: 0,
        textStyle: { fontSize: 11, color: "#475569" },
      },
      grid: { top: 20, left: 44, right: 16, bottom: 52, containLabel: true },
      xAxis: {
        type: "category",
        data: retrievalRuns.map((r) => r.system_id),
        axisLabel: { fontSize: 10, color: "#334155" },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 1,
        axisLabel: {
          formatter: (v: number) => v.toFixed(1),
          fontSize: 10,
          color: "#475569",
        },
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
      },
      series: [
        {
          name: "P@5",
          type: "bar",
          barMaxWidth: 16,
          itemStyle: { color: "#64748B", borderRadius: [2, 2, 0, 0] },
          data: retrievalRuns.map((r) =>
            r.retrieval_precision_at_5 !== null &&
            r.retrieval_precision_at_5 !== undefined
              ? Number(r.retrieval_precision_at_5.toFixed(3))
              : null,
          ),
        },
        {
          name: "Recall@5",
          type: "bar",
          barMaxWidth: 16,
          itemStyle: { color: "#0EA5E9", borderRadius: [2, 2, 0, 0] },
          data: retrievalRuns.map((r) =>
            r.retrieval_recall_at_5 !== null &&
            r.retrieval_recall_at_5 !== undefined
              ? Number(r.retrieval_recall_at_5.toFixed(3))
              : null,
          ),
        },
        {
          name: "Hit@5",
          type: "bar",
          barMaxWidth: 16,
          itemStyle: { color: "#10B981", borderRadius: [2, 2, 0, 0] },
          data: retrievalRuns.map((r) =>
            r.retrieval_hit_rate_at_5 !== null &&
            r.retrieval_hit_rate_at_5 !== undefined
              ? Number(r.retrieval_hit_rate_at_5.toFixed(3))
              : null,
          ),
        },
        {
          name: "MRR",
          type: "bar",
          barMaxWidth: 16,
          itemStyle: { color: "#1D4ED8", borderRadius: [2, 2, 0, 0] },
          data: retrievalRuns.map((r) =>
            r.retrieval_mrr !== null && r.retrieval_mrr !== undefined
              ? Number(r.retrieval_mrr.toFixed(3))
              : null,
          ),
        },
        {
          name: "nDCG@5",
          type: "bar",
          barMaxWidth: 16,
          itemStyle: { color: "#7C3AED", borderRadius: [2, 2, 0, 0] },
          data: retrievalRuns.map((r) =>
            r.retrieval_ndcg_at_5 !== null && r.retrieval_ndcg_at_5 !== undefined
              ? Number(r.retrieval_ndcg_at_5.toFixed(3))
              : null,
          ),
        },
      ],
    };
  }, [retrievalRuns]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Retrieval Ranking Quality (Top-5 Evidence Index)</CardTitle>
        <CardDescription>
          Evaluates BM25, dense BGE vector, hybrid RRF, and full SQL+RAG routing across 16 positive
          retrieval queries (unannotated policy tracked separately).
        </CardDescription>
      </CardHeader>
      <CardContent>
        <EChart
          option={option}
          height={290}
          ariaLabel="Retrieval precision recall hit rate MRR and nDCG at 5 comparison"
        />
      </CardContent>
    </Card>
  );
}

interface CategoryAccuracyChartProps {
  run: EvaluationSystemRunModel;
}

export function CategoryAccuracyChart({ run }: CategoryAccuracyChartProps) {
  const categories = useMemo(() => {
    const items = (run.category_breakdown ??
      []) as unknown as EvaluationCategorySummary[];
    return [...items].sort((a, b) => a.pass_rate - b.pass_rate);
  }, [run.category_breakdown]);

  const option = useMemo<EChartsOption>(() => {
    return {
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      grid: { top: 12, left: 16, right: 32, bottom: 16, containLabel: true },
      xAxis: {
        type: "value",
        min: 0,
        max: 100,
        axisLabel: { formatter: "{value}%", fontSize: 10, color: "#475569" },
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
      },
      yAxis: {
        type: "category",
        data: categories.map(
          (c) =>
            `${formatCategoryLabel(c.category)} (${c.passed_cases}/${c.total_cases})`,
        ),
        axisLabel: { fontSize: 10, color: "#334155" },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
      },
      series: [
        {
          name: "Category Pass %",
          type: "bar",
          barMaxWidth: 16,
          data: categories.map((c) => {
            const pct = Number((c.pass_rate * 100).toFixed(1));
            const color =
              pct >= 85 ? "#059669" : pct >= 60 ? "#1D4ED8" : "#D97706";
            return {
              value: pct,
              itemStyle: { color, borderRadius: [0, 3, 3, 0] },
            };
          }),
        },
      ],
    };
  }, [categories]);

  const badge = providerKindBadge(run.provider_kind);

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>
            Disaggregated Accuracy by Category — {run.system_id}
          </CardTitle>
          <Badge variant={badge.variant} className="text-[10px]">
            {badge.label}
          </Badge>
        </div>
        <CardDescription>
          Sorted lowest-to-highest so domain-specific weak spots are never hidden inside an overall
          average score.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <EChart
          option={option}
          height={Math.max(260, categories.length * 24 + 40)}
          ariaLabel={`Category pass rate breakdown for ${run.system_id}`}
        />
      </CardContent>
    </Card>
  );
}

interface LatencyHistogramChartProps {
  run: EvaluationSystemRunModel;
}

export function LatencyHistogramChart({ run }: LatencyHistogramChartProps) {
  const buckets = useMemo(() => run.latency_buckets ?? [], [run.latency_buckets]);
  const stats = run.latency_stats_ms ?? {};

  const option = useMemo<EChartsOption>(() => {
    return {
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      grid: { top: 20, left: 36, right: 16, bottom: 28, containLabel: true },
      xAxis: {
        type: "category",
        data: buckets.map((b) => b.label),
        axisLabel: { fontSize: 11, color: "#334155" },
        axisLine: { lineStyle: { color: "#CBD5E1" } },
      },
      yAxis: {
        type: "value",
        minInterval: 1,
        axisLabel: { fontSize: 10, color: "#475569" },
        splitLine: { lineStyle: { color: "#E2E8F0", type: "dashed" } },
      },
      series: [
        {
          name: "Cases",
          type: "bar",
          barMaxWidth: 38,
          itemStyle: { color: "#0F766E", borderRadius: [3, 3, 0, 0] },
          data: buckets.map((b) => b.count),
        },
      ],
    };
  }, [buckets]);

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>Latency Distribution & Budget — {run.system_id}</CardTitle>
          <span className="font-mono text-[11px] text-[#475569]">
            Tokens: {run.total_tokens_used}
          </span>
        </div>
        <CardDescription>
          Per-case wall-clock execution histogram ({run.total_cases} evaluated cases; overall pass{" "}
          {formatPct(run.overall_pass_rate)}).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <EChart
          option={option}
          height={230}
          ariaLabel={`Latency histogram for ${run.system_id}`}
        />
        <div className="grid grid-cols-2 gap-2 border-t border-[#E2E8F0] pt-3 sm:grid-cols-4">
          <div className="rounded bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] font-medium text-[#475569] uppercase">
              Mean
            </div>
            <div className="font-mono text-xs font-semibold text-[#0F172A]">
              {formatMs(stats.mean_ms)}
            </div>
          </div>
          <div className="rounded bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] font-medium text-[#475569] uppercase">
              p50 Median
            </div>
            <div className="font-mono text-xs font-semibold text-[#0F172A]">
              {formatMs(stats.p50_ms)}
            </div>
          </div>
          <div className="rounded bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] font-medium text-[#475569] uppercase">
              p95 Tail
            </div>
            <div className="font-mono text-xs font-semibold text-[#0F172A]">
              {formatMs(stats.p95_ms)}
            </div>
          </div>
          <div className="rounded bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] font-medium text-[#475569] uppercase">
              Max
            </div>
            <div className="font-mono text-xs font-semibold text-[#0F172A]">
              {formatMs(stats.max_ms)}
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
