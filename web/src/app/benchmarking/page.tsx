"use client";

import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import type { ColumnDef } from "@tanstack/react-table";
import {
  ArrowLeftRight,
  FileSearch,
  Scale,
  ShieldAlert,
} from "lucide-react";
import { BenchmarkHeatmapChart } from "@/components/charts/CoverageHeatmapChart";
import {
  buildTimeSeriesFromGrowth,
  buildTimeSeriesFromIndexed,
  TimeSeriesChart,
} from "@/components/charts/TimeSeriesChart";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { MethodologyPopover } from "@/components/common/MethodologyPopover";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { QuantourApiError } from "@/lib/api/client";
import {
  useBenchmarkMatrix,
  useBenchmarks,
  useCompanies,
  useCompareEntities,
  useMetrics,
  useScopes,
  useTimeseries,
} from "@/lib/api/queries";
import type {
  DiagnosticMessageModel,
  GrowthObservationModel,
  PeerRankEntryModel,
  TieMethod,
} from "@/lib/api/types";
import {
  DEFAULT_SCOPE_GROUP,
  getCompanyColor,
  getCompanyName,
  getCompanyShortName,
  getScopeGroupLabel,
  SCOPE_GROUP_METADATA,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import {
  formatBpsChange,
  formatMetricValue,
  formatNumber,
  formatPctChange,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { cn } from "@/lib/utils";

interface EnrichedRankRow extends PeerRankEntryModel {
  qoq_pct?: number | null;
  qoq_pp?: number | null;
  yoy_pct?: number | null;
  yoy_pp?: number | null;
}

const LOWER_IS_BETTER_METRICS = new Set([
  "gross_npa_ratio",
  "net_npa_ratio",
  "gross_npa",
  "cost_to_income_ratio",
  "credit_to_deposit_ratio",
  "interest_expense",
]);

export default function CompetitiveBenchmarkingPage() {
  const { industryId, periodId, scopeGroup, setScopeGroup } =
    useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();
  const requestedMetric = useSearchParams().get("metric");
  const initialMetric = requestedMetric || (industryId === "banking" ? "net_interest_income" : "revenue");

  const metricsQuery = useMetrics(industryId);
  const scopesQuery = useScopes(industryId);
  const companiesQuery = useCompanies(industryId);

  const [metricId, setMetricId] = useState(initialMetric);
  const [selectedCompanies, setSelectedCompanies] = useState<string[]>([]);
  const [tieMethod, setTieMethod] = useState<TieMethod>("min");
  const [higherIsBetter, setHigherIsBetter] = useState(!LOWER_IS_BETTER_METRICS.has(initialMetric));
  const [includeSum, setIncludeSum] = useState<boolean>(false);
  const [trendIndexed, setTrendIndexed] = useState<boolean>(false);
  const [companyA, setCompanyA] = useState<string>("airtel");
  const [companyB, setCompanyB] = useState<string>("jio");

  const metricsList = useMemo(
    () => {
      const items = metricsQuery.data?.items ?? [];
      const scoped = items.filter(({ observed_scope_groups }) => observed_scope_groups?.includes(scopeGroup));
      return scoped.length > 0 ? scoped : items;
    },
    [metricsQuery.data, scopeGroup],
  );
  const companiesList = useMemo(
    () => (companiesQuery.data?.items ?? []).filter((c) => c.company_id !== "industry_regulator"),
    [companiesQuery.data],
  );
  const scopeGroupsList = useMemo(
    () => scopesQuery.data?.scope_groups ?? [],
    [scopesQuery.data],
  );

  // Resolve industry-safe defaults synchronously so switching verticals never sends stale metric/company IDs
  const effectiveMetricId = useMemo(() => {
    if (metricsList.length > 0) {
      if (metricsList.some((m) => m.metric_id === metricId)) return metricId;
      return metricsList[0]!.metric_id;
    }
    return industryId === "banking" ? "net_interest_income" : "revenue";
  }, [metricsList, metricId, industryId]);

  const effectiveCompanyA = useMemo(() => {
    if (companiesList.length > 0) {
      if (companiesList.some((c) => c.company_id === companyA)) return companyA;
      return companiesList[0]!.company_id;
    }
    return industryId === "banking" ? "hdfc" : "airtel";
  }, [companiesList, companyA, industryId]);

  const effectiveCompanyB = useMemo(() => {
    if (companiesList.length > 1) {
      if (
        companiesList.some((c) => c.company_id === companyB) &&
        companyB !== effectiveCompanyA
      ) {
        return companyB;
      }
      const alt = companiesList.find((c) => c.company_id !== effectiveCompanyA);
      if (alt) return alt.company_id;
    }
    return industryId === "banking" ? "icici" : "jio";
  }, [companiesList, companyB, effectiveCompanyA, industryId]);

  useEffect(() => {
    setMetricId(initialMetric);
    setHigherIsBetter(!LOWER_IS_BETTER_METRICS.has(initialMetric));
    setIncludeSum(false);
    setSelectedCompanies([]);
  }, [industryId, initialMetric]);

  const activeMetric = useMemo(
    () => metricsList.find((m) => m.metric_id === effectiveMetricId),
    [metricsList, effectiveMetricId],
  );
  const activeScopeMeta = SCOPE_GROUP_METADATA[scopeGroup];
  const isIsolatedScope = activeScopeMeta
    ? !activeScopeMeta.peerComparable
    : false;

  // Keep company list seeded cleanly once loaded or when industry switches
  useEffect(() => {
    if (companiesList.length > 0) {
      const validIds = new Set(companiesList.map((c) => c.company_id));
      const allValid =
        selectedCompanies.length > 0 &&
        selectedCompanies.every((id) => validIds.has(id));
      if (!allValid) {
        setSelectedCompanies(companiesList.map((c) => c.company_id));
      }
    }
  }, [companiesList, selectedCompanies]);

  const companyFilterParam = useMemo(() => {
    const validSet = new Set(companiesList.map((c) => c.company_id));
    const filtered = selectedCompanies.filter((id) => validSet.has(id));
    if (filtered.length === 0 || filtered.length === companiesList.length) {
      return undefined;
    }
    return filtered;
  }, [selectedCompanies, companiesList]);

  const benchmarksQuery = useBenchmarks({
    industry_id: industryId,
    metric_id: effectiveMetricId,
    period_id: periodId,
    scope_group: scopeGroup,
    company_ids: companyFilterParam,
    tie_method: tieMethod,
    higher_is_better: higherIsBetter,
    include_sum: includeSum,
    strict: true,
  });

  const matrixQuery = useBenchmarkMatrix({
    industry_id: industryId,
    metric_id: effectiveMetricId,
    scope_group: scopeGroup,
    company_ids: companyFilterParam,
    tie_method: tieMethod,
  });

  const timeseriesQuery = useTimeseries({
    industry_id: industryId,
    metric_id: effectiveMetricId,
    scope_group: scopeGroup,
    company_ids: companyFilterParam,
  });

  const compareQuery = useCompareEntities({
    industry_id: industryId,
    company_a: effectiveCompanyA,
    company_b: effectiveCompanyB,
    metric_id: effectiveMetricId,
    period_id: periodId,
    scope_group: scopeGroup,
  });

  const toggleCompany = (compId: string) => {
    setSelectedCompanies((prev) => {
      if (prev.includes(compId)) {
        if (prev.length <= 1) return prev; // Keep at least 1 company selected
        return prev.filter((id) => id !== compId);
      }
      return [...prev, compId];
    });
  };

  const handleMetricChange = (nextMetricId: string) => {
    setMetricId(nextMetricId);
    setHigherIsBetter(!LOWER_IS_BETTER_METRICS.has(nextMetricId));
    const meta = metricsList.find((m) => m.metric_id === nextMetricId);
    if (meta && !meta.is_peer_summable) {
      setIncludeSum(false);
    }
  };

  // Enrich ranking rows with QoQ & YoY from timeseries growth_series
  const enrichedRankings = useMemo<EnrichedRankRow[]>(() => {
    const rankings = benchmarksQuery.data?.rankings ?? [];
    const growthSeries = timeseriesQuery.data?.growth_series ?? [];
    const growthMap = new Map<string, GrowthObservationModel>();
    for (const g of growthSeries) {
      if (g.period === periodId) {
        growthMap.set(`${g.company_id}::${g.reporting_scope}`, g);
      }
    }
    return rankings.map((r) => {
      const g = growthMap.get(`${r.company_id}::${r.reporting_scope}`);
      return {
        ...r,
        qoq_pct: g?.qoq_pct ?? null,
        qoq_pp: g?.qoq_pp_change ?? null,
        yoy_pct: g?.yoy_pct ?? null,
        yoy_pp: g?.yoy_pp_change ?? null,
      };
    });
  }, [benchmarksQuery.data, timeseriesQuery.data, periodId]);

  const rankingColumns = useMemo<ColumnDef<EnrichedRankRow>[]>(
    () => [
      {
        accessorKey: "rank",
        header: "Rank",
        cell: ({ row }) => {
          const r = row.original;
          const displayRank =
            tieMethod === "average" && r.average_rank !== null && r.average_rank !== undefined
              ? formatNumber(r.average_rank, 1)
              : String(r.rank);
          return (
            <div className="flex items-center gap-1.5">
              <span className="inline-flex h-5 min-w-6 items-center justify-center rounded border border-[#E2E8F0] bg-slate-50 px-1.5 font-mono text-[11px] font-semibold text-[#0F172A]">
                #{displayRank}
              </span>
              {r.tied_count > 1 ? (
                <Badge variant="outline" className="font-mono text-[9px]">
                  T-{r.tied_count}
                </Badge>
              ) : null}
            </div>
          );
        },
      },
      {
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => (
          <div className="flex items-center gap-2">
            <span
              className="h-2.5 w-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: getCompanyColor(row.original.company_id) }}
            />
            <span className="font-medium text-[#0F172A]">
              {getCompanyName(row.original.company_id, row.original.company_name)}
            </span>
          </div>
        ),
      },
      {
        accessorKey: "reporting_scope",
        header: "Reporting Scope",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-[10px]">
            {row.original.reporting_scope}
          </Badge>
        ),
      },
      {
        accessorKey: "value",
        header: "Value",
        meta: { align: "right" },
        cell: ({ row }) => (
          <span className="font-mono font-semibold text-[#0F172A]">
            {formatMetricValue(row.original.value, row.original.unit)}
          </span>
        ),
      },
      {
        id: "qoq",
        header: "QoQ",
        meta: { align: "right" },
        accessorFn: (row) =>
          row.unit === "PERCENT" || row.unit === "PERCENTAGE_POINTS"
            ? row.qoq_pp
            : row.qoq_pct,
        cell: ({ row }) => {
          const isPp =
            row.original.unit === "PERCENT" ||
            row.original.unit === "PERCENTAGE_POINTS";
          const val = isPp ? row.original.qoq_pp : row.original.qoq_pct;
          return (
            <span
              className={cn(
                "font-mono text-xs",
                val !== null && val !== undefined && val > 0
                  ? "text-emerald-700"
                  : val !== null && val !== undefined && val < 0
                    ? "text-rose-700"
                    : "text-[#475569]",
              )}
            >
              {isPp ? formatPpChange(val) : formatPctChange(val)}
            </span>
          );
        },
      },
      {
        id: "yoy",
        header: "YoY",
        meta: { align: "right" },
        accessorFn: (row) =>
          row.unit === "PERCENT" || row.unit === "PERCENTAGE_POINTS"
            ? row.yoy_pp
            : row.yoy_pct,
        cell: ({ row }) => {
          const isPp =
            row.original.unit === "PERCENT" ||
            row.original.unit === "PERCENTAGE_POINTS";
          const val = isPp ? row.original.yoy_pp : row.original.yoy_pct;
          return (
            <span
              className={cn(
                "font-mono text-xs",
                val !== null && val !== undefined && val > 0
                  ? "text-emerald-700"
                  : val !== null && val !== undefined && val < 0
                    ? "text-rose-700"
                    : "text-[#475569]",
              )}
            >
              {isPp ? formatPpChange(val) : formatPctChange(val)}
            </span>
          );
        },
      },
      {
        accessorKey: "pct_vs_peer_mean",
        header: "vs. Peer Mean",
        meta: { align: "right" },
        cell: ({ row }) => {
          const isPp =
            row.original.unit === "PERCENT" ||
            row.original.unit === "PERCENTAGE_POINTS";
          return (
            <div className="flex flex-col items-end font-mono text-[11px]">
              <span className="text-[#0F172A]">
                {isPp
                  ? formatPpChange(row.original.delta_vs_peer_mean)
                  : formatPctChange(row.original.pct_vs_peer_mean)}
              </span>
              {!isPp ? (
                <span className="text-[10px] text-[#475569]">
                  Δ {formatMetricValue(row.original.delta_vs_peer_mean, row.original.unit)}
                </span>
              ) : null}
            </div>
          );
        },
      },
      {
        id: "evidence",
        header: "Evidence",
        enableSorting: false,
        meta: { align: "right" },
        cell: ({ row }) => (
          <Button
            variant="ghost"
            size="xs"
            onClick={() =>
              openEvidence({
                kind: "slice",
                title: `${getCompanyName(row.original.company_id)} · ${row.original.metric_id} (${row.original.period})`,
                companyId: row.original.company_id,
                periodId: row.original.period,
                metricId: row.original.metric_id,
                reportingScope: row.original.reporting_scope,
                scopeGroup: row.original.scope_group,
                formula: row.original.formula,
                diagnostics: row.original.diagnostics,
                limitations: row.original.limitations,
              })
            }
            className="h-6 gap-1 text-[11px] text-[#1D4ED8]"
          >
            <FileSearch className="size-3" />
            <span>Inspect</span>
          </Button>
        ),
      },
    ],
    [tieMethod, openEvidence],
  );

  const trendSeries = useMemo(() => {
    const ts = timeseriesQuery.data;
    if (!ts) return [];
    return trendIndexed
      ? buildTimeSeriesFromIndexed(ts.indexed_series ?? [])
      : buildTimeSeriesFromGrowth(ts.growth_series ?? []);
  }, [timeseriesQuery.data, trendIndexed]);

  // Combine diagnostics & limitations across all active queries and errors
  const { combinedDiagnostics, combinedLimitations } = useMemo(() => {
    const diags: DiagnosticMessageModel[] = [
      ...(benchmarksQuery.data?.diagnostics ?? []),
      ...(matrixQuery.data?.diagnostics ?? []),
      ...(timeseriesQuery.data?.diagnostics ?? []),
      ...(compareQuery.data?.diagnostics ?? []),
    ];
    const lims: string[] = [
      ...(benchmarksQuery.data?.limitations ?? []),
      ...(matrixQuery.data?.limitations ?? []),
      ...(timeseriesQuery.data?.limitations ?? []),
      ...(compareQuery.data?.limitations ?? []),
    ];

    for (const err of [
      benchmarksQuery.error,
      matrixQuery.error,
      timeseriesQuery.error,
      compareQuery.error,
    ]) {
      if (err instanceof QuantourApiError && err.diagnostics.length > 0) {
        diags.push(...err.diagnostics);
      }
    }
    return { combinedDiagnostics: diags, combinedLimitations: lims };
  }, [
    benchmarksQuery.data,
    benchmarksQuery.error,
    matrixQuery.data,
    matrixQuery.error,
    timeseriesQuery.data,
    timeseriesQuery.error,
    compareQuery.data,
    compareQuery.error,
  ]);

  const benchmarksErr = benchmarksQuery.error;
  const aggregate = benchmarksQuery.data?.aggregate;
  const weightEntries = Object.entries(aggregate?.weights_used ?? {});
  const weightUnit =
    metricsList.find((m) => m.metric_id === aggregate?.weight_metric_id)
      ?.canonical_unit ?? undefined;

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Competitive Benchmarking
            </h1>
            <Badge variant="primary" className="font-mono text-[11px]">
              {formatPeriodShort(periodId)} · {periodId}
            </Badge>
            <Badge
              variant={isIsolatedScope ? "warning" : "outline"}
              className="text-[11px]"
            >
              {getScopeGroupLabel(scopeGroup)}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#475569]">
            Compare company results in the same reporting scope across quarters.
          </p>
        </div>

        {activeMetric ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline" className="font-mono text-[10px]">
              Unit: {activeMetric.canonical_unit}
            </Badge>
            <Badge
              variant={activeMetric.is_peer_summable ? "success" : "secondary"}
              className="font-mono text-[10px]"
            >
              {activeMetric.is_peer_summable
                ? "Peer-Summable (flow_sum)"
                : `Non-Summable (${activeMetric.aggregation_method})`}
            </Badge>
          </div>
        ) : null}
      </div>

      {/* Controls Bar */}
      <Card>
        <CardContent className="space-y-3 p-3.5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-4">
            {/* Metric Selector */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Canonical Metric
              </label>
              <Select value={effectiveMetricId} onValueChange={handleMetricChange}>
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {metricsList.map((m) => (
                    <SelectItem key={m.metric_id} value={m.metric_id}>
                      <span>{m.metric_name}</span>
                      <span className="ml-1.5 font-mono text-[10px] text-slate-500">
                        ({m.canonical_unit})
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Scope Group Selector */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Scope Group Perimeter
              </label>
              <Select value={scopeGroup} onValueChange={setScopeGroup}>
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {scopeGroupsList.map((sg) => {
                    const meta = SCOPE_GROUP_METADATA[sg.scope_group];
                    const peerComparable =
                      meta?.peerComparable ??
                      (sg.observed_companies?.length ?? 0) > 1;
                    return (
                      <SelectItem key={sg.scope_group} value={sg.scope_group}>
                        <span className="flex items-center gap-1.5">
                          <span>{meta?.shortLabel ?? sg.scope_group}</span>
                          {!peerComparable ? (
                            <span className="rounded bg-amber-50 px-1 text-[10px] text-amber-800">
                              Isolated
                            </span>
                          ) : null}
                        </span>
                      </SelectItem>
                    );
                  })}
                </SelectContent>
              </Select>
            </div>

            {/* Tie Method */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Tie Ranking Rule
              </label>
              <Select
                value={tieMethod}
                onValueChange={(v) => setTieMethod(v as TieMethod)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="min">min (1, 1, 3)</SelectItem>
                  <SelectItem value="dense">dense (1, 1, 2)</SelectItem>
                  <SelectItem value="average">average (1.5, 1.5, 3)</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {/* Direction & Peer Sum Toggles */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Ranking &amp; Additivity Guard
              </label>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setHigherIsBetter((v) => !v)}
                  className={cn(
                    "h-8 cursor-pointer rounded-md border px-2.5 text-xs font-medium transition-colors",
                    higherIsBetter
                      ? "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                      : "border-[#CBD5E1] bg-white text-[#475569]",
                  )}
                >
                  {higherIsBetter ? "Higher is Better" : "Lower is Better"}
                </button>
                <button
                  type="button"
                  onClick={() => setIncludeSum((v) => !v)}
                  className={cn(
                    "h-8 cursor-pointer rounded-md border px-2.5 text-xs font-medium transition-colors",
                    includeSum
                      ? activeMetric && !activeMetric.is_peer_summable
                        ? "border-amber-400 bg-amber-50 text-amber-900"
                        : "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                      : "border-[#CBD5E1] bg-white text-[#475569]",
                  )}
                >
                  Peer Sum: {includeSum ? "On" : "Off"}
                </button>
              </div>
            </div>
          </div>

          {/* Company Multi-Select Toggles */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-[11px] font-medium text-[#475569]">
                Companies:
              </span>
              {companiesList.map((c) => {
                const active = selectedCompanies.includes(c.company_id);
                return (
                  <button
                    key={c.company_id}
                    type="button"
                    onClick={() => toggleCompany(c.company_id)}
                    aria-pressed={active}
                    className={cn(
                      "inline-flex cursor-pointer items-center gap-1.5 rounded border px-2.5 py-1 text-xs font-medium transition-colors",
                      active
                        ? "border-[#0F172A] bg-slate-900 text-white"
                        : "border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]",
                    )}
                  >
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: getCompanyColor(c.company_id) }}
                    />
                    <span>{getCompanyShortName(c.company_id, c.company_name)}</span>
                  </button>
                );
              })}
            </div>

            {activeMetric?.comparability_notes ? (
              <span className="text-[11px] text-[#475569]">
                {activeMetric.comparability_notes}
              </span>
            ) : null}
          </div>

          {/* Explicit Isolated Scope Warning */}
          {isIsolatedScope ? (
            <div className="flex items-start gap-2 rounded border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-950">
              <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-700" />
              <div className="flex-1">
                <span className="font-semibold">
                  Isolated Scope Selected ({scopeGroup}):
                </span>{" "}
                {activeScopeMeta?.description} Cross-company peer benchmarking
                typically requires at least 2 comparable operators in the same
                scope group.
              </div>
              <Button
                variant="outline"
                size="xs"
                onClick={() => setScopeGroup(DEFAULT_SCOPE_GROUP)}
                className="shrink-0 bg-white"
              >
                Reset to India Reported
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Graceful Error / Strict Guard Handler */}
      {benchmarksErr ? (
        <StateBanner
          variant={benchmarksErr.statusCode === 422 ? "blocked" : "error"}
          title={
            benchmarksErr.statusCode === 422
              ? "Comparability / Additivity Guard Triggered (HTTP 422)"
              : "Benchmark Query Failed"
          }
          code={benchmarksErr.code}
          message={benchmarksErr.message}
          actionLabel={
            includeSum && activeMetric && !activeMetric.is_peer_summable
              ? "Disable Non-Additive Peer Sum"
              : isIsolatedScope
                ? "Switch to India Reported"
                : "Retry"
          }
          onAction={() => {
            if (includeSum && activeMetric && !activeMetric.is_peer_summable) {
              setIncludeSum(false);
            } else if (isIsolatedScope) {
              setScopeGroup(DEFAULT_SCOPE_GROUP);
            } else {
              benchmarksQuery.refetch();
            }
          }}
        />
      ) : null}

      {/* Main Benchmarking Results: Rankings Table + Peer Aggregates */}
      {benchmarksQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <LoadingBlock className="xl:col-span-8" rows={4} />
          <LoadingBlock className="xl:col-span-4" rows={4} />
        </div>
      ) : !benchmarksErr && benchmarksQuery.data ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Side-by-Side KPI Rankings DataTable */}
          <Card className="xl:col-span-8">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>
                  Peer Rankings · {activeMetric?.metric_name ?? effectiveMetricId} (
                  {formatPeriodShort(periodId)})
                </CardTitle>
                <CardDescription>
                  Ranked by{" "}
                  <code className="font-mono">{tieMethod}</code> tie rule ·{" "}
                  {higherIsBetter ? "higher is better" : "lower is better"}
                </CardDescription>
              </div>
              <CardAction>
                <MethodologyPopover
                  title={`${activeMetric?.metric_name ?? effectiveMetricId} Ranking`}
                  formula={benchmarksQuery.data.formula}
                  methodology={activeMetric?.comparability_notes}
                  scopeLabel={benchmarksQuery.data.scope_group ?? scopeGroup}
                  limitations={benchmarksQuery.data.limitations}
                  sourcesCount={benchmarksQuery.data.sources?.length}
                  onInspectSources={() =>
                    openEvidence({
                      kind: "sources",
                      title: `Benchmark Sources · ${effectiveMetricId} (${periodId})`,
                      formula: benchmarksQuery.data?.formula,
                      sources: benchmarksQuery.data?.sources ?? [],
                      diagnostics: benchmarksQuery.data?.diagnostics,
                      limitations: benchmarksQuery.data?.limitations,
                    })
                  }
                />
              </CardAction>
            </CardHeader>
            <CardContent className="p-0">
              <DataTable
                data={enrichedRankings}
                columns={rankingColumns}
                className="rounded-none border-0"
                emptyMessage={`No valid observations in scope_group '${scopeGroup}' for ${effectiveMetricId} at ${periodId}.`}
              />
            </CardContent>
          </Card>

          {/* Peer Aggregates Comparison Card */}
          <Card className="xl:col-span-4">
            <CardHeader className="flex flex-row items-center justify-between gap-2">
              <div>
                <CardTitle>Peer Aggregates</CardTitle>
                <CardDescription>
                  {aggregate?.company_count ?? 0} peer
                  {aggregate?.company_count === 1 ? "" : "s"} in scope
                </CardDescription>
              </div>
              <CardAction>
                <Badge
                  variant={
                    aggregate?.status === "ok" ? "success" : "warning"
                  }
                  className="font-mono text-[10px] uppercase"
                >
                  {aggregate?.status ?? "—"}
                </Badge>
              </CardAction>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-2.5">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Unweighted Mean
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      aggregate?.unweighted_mean,
                      benchmarksQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-2.5">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Weighted Mean
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      aggregate?.weighted_mean,
                      benchmarksQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-2.5">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Median
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      aggregate?.median,
                      benchmarksQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-2.5">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Min / Max Spread
                  </div>
                  <div className="mt-1 font-mono text-xs font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      aggregate?.min_value,
                      benchmarksQuery.data.unit,
                      { decimals: 0 },
                    )}{" "}
                    –{" "}
                    {formatMetricValue(
                      aggregate?.max_value,
                      benchmarksQuery.data.unit,
                      { decimals: 0 },
                    )}
                  </div>
                </div>
              </div>

              {/* Guarded Peer Sum Row */}
              <div className="flex items-center justify-between gap-2 rounded border border-[#E2E8F0] bg-white px-3 py-2 text-xs">
                <div className="flex items-center gap-1.5 text-[#475569]">
                  <Scale className="size-3.5" />
                  <span>Guarded Peer Sum</span>
                </div>
                {aggregate?.aggregate_sum !== null &&
                aggregate?.aggregate_sum !== undefined ? (
                  <span className="font-mono font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      aggregate.aggregate_sum,
                      benchmarksQuery.data.unit,
                    )}
                  </span>
                ) : (
                  <Badge variant="outline" className="font-mono text-[10px]">
                    {includeSum ? "Blocked" : "Not Requested / Non-Additive"}
                  </Badge>
                )}
              </div>

              {/* Weight metric disclosure */}
              {aggregate?.weight_metric_id ? (
                <div className="space-y-1.5 rounded border border-[#E2E8F0] bg-slate-50/60 p-2.5 text-[11px]">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[#475569]">
                      Weight Metric
                    </span>
                    <span className="font-mono text-[#0F172A]">
                      {aggregate.weight_metric_id}
                    </span>
                  </div>
                  {weightEntries.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      {weightEntries.map(([comp, w]) => (
                        <Badge
                          key={comp}
                          variant="secondary"
                          className="font-mono text-[10px]"
                        >
                          {getCompanyShortName(comp)}:{" "}
                          {formatMetricValue(w, weightUnit)}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}

              <Button
                variant="outline"
                size="xs"
                onClick={() =>
                  openEvidence({
                    kind: "sources",
                    title: `Peer Aggregates · ${effectiveMetricId} (${periodId})`,
                    formula: aggregate?.formula,
                    sources: aggregate?.sources ?? benchmarksQuery.data?.sources ?? [],
                    diagnostics: aggregate?.diagnostics,
                    limitations: aggregate?.limitations,
                  })
                }
                className="w-full gap-1.5"
              >
                <FileSearch className="size-3.5" />
                <span>
                  Inspect Aggregate Provenance (
                  {benchmarksQuery.data.sources?.length ?? 0} sources)
                </span>
              </Button>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {/* Multi-period Heatmap & Historical Trends */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-6">
          <CardHeader>
            <CardTitle>Multi-Period Competitive Heatmap</CardTitle>
            <CardDescription>
              Companies × Quarters with explicit Quarantined (Q), Not
              Applicable (N/A), and Not Disclosed (N/D) cell states
            </CardDescription>
          </CardHeader>
          <CardContent>
            {matrixQuery.isLoading ? (
              <LoadingBlock rows={3} />
            ) : matrixQuery.error ? (
              <StateBanner
                variant="warning"
                title="Multi-period matrix unavailable"
                code={
                  matrixQuery.error instanceof QuantourApiError
                    ? matrixQuery.error.code
                    : "MATRIX_ERROR"
                }
                message={matrixQuery.error.message}
              />
            ) : matrixQuery.data ? (
              <BenchmarkHeatmapChart
                matrix={matrixQuery.data}
                companyIds={companyFilterParam}
                onCellClick={(cell) =>
                  openEvidence({
                    kind: "slice",
                    title: `${getCompanyName(cell.companyId)} · ${effectiveMetricId} (${cell.periodId})`,
                    companyId: cell.companyId,
                    periodId: cell.periodId,
                    metricId: effectiveMetricId,
                    reportingScope: cell.reportingScope,
                    scopeGroup,
                  })
                }
              />
            ) : null}
          </CardContent>
        </Card>

        <Card className="xl:col-span-6">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>Historical Peer Trajectory</CardTitle>
              <CardDescription>
                {trendIndexed
                  ? "Base-100 indexed trajectory from earliest valid quarter"
                  : `Raw values in ${activeMetric?.canonical_unit ?? "native unit"} (connectNulls: false)`}
              </CardDescription>
            </div>
            <CardAction>
              <div className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setTrendIndexed(false)}
                  className={cn(
                    "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                    !trendIndexed
                      ? "bg-white text-[#0F172A] shadow-xs"
                      : "text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  Raw
                </button>
                <button
                  type="button"
                  onClick={() => setTrendIndexed(true)}
                  className={cn(
                    "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                    trendIndexed
                      ? "bg-white text-[#0F172A] shadow-xs"
                      : "text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  Base-100
                </button>
              </div>
            </CardAction>
          </CardHeader>
          <CardContent>
            {timeseriesQuery.isLoading ? (
              <LoadingBlock rows={4} />
            ) : timeseriesQuery.error ? (
              <StateBanner
                variant="warning"
                title="Historical trajectory unavailable"
                code={
                  timeseriesQuery.error instanceof QuantourApiError
                    ? timeseriesQuery.error.code
                    : "TIMESERIES_ERROR"
                }
                message={timeseriesQuery.error.message}
              />
            ) : trendSeries.length === 0 ? (
              <StateBanner
                variant="insufficient_data"
                title="No time-series points"
                message={`No valid historical series for '${effectiveMetricId}' in '${scopeGroup}'.`}
              />
            ) : (
              <TimeSeriesChart
                calendar={matrixQuery.data?.periods ?? []}
                series={trendSeries}
                unit={timeseriesQuery.data?.unit ?? activeMetric?.canonical_unit ?? "UNKNOWN"}
                isIndexed={trendIndexed}
                height={250}
                onPointClick={(pt) => {
                  if (pt.companyId) {
                    openEvidence({
                      kind: "slice",
                      title: `${getCompanyName(pt.companyId)} · ${effectiveMetricId} (${pt.period})`,
                      companyId: pt.companyId,
                      periodId: pt.period,
                      metricId: effectiveMetricId,
                      reportingScope: pt.reportingScope,
                      scopeGroup,
                    });
                  }
                }}
              />
            )}
          </CardContent>
        </Card>
      </div>

      {/* Head-to-Head Pairwise Entity Comparison */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>Pairwise Head-to-Head Entity Comparison</CardTitle>
            <CardDescription>
              Explicit separation of absolute delta, relative %, percentage-point
              (pp), and basis-point (bps) differences at{" "}
              {formatPeriodShort(periodId)}
            </CardDescription>
          </div>
          <CardAction className="flex flex-wrap items-center gap-2">
            <Select value={effectiveCompanyA} onValueChange={setCompanyA}>
              <SelectTrigger size="sm" className="min-w-[130px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {companiesList.map((c) => (
                  <SelectItem key={c.company_id} value={c.company_id}>
                    A: {getCompanyShortName(c.company_id, c.company_name)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <ArrowLeftRight className="size-3.5 text-[#475569]" />
            <Select value={effectiveCompanyB} onValueChange={setCompanyB}>
              <SelectTrigger size="sm" className="min-w-[130px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {companiesList.map((c) => (
                  <SelectItem key={c.company_id} value={c.company_id}>
                    B: {getCompanyShortName(c.company_id, c.company_name)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </CardAction>
        </CardHeader>
        <CardContent>
          {compareQuery.isLoading ? (
            <LoadingBlock rows={2} />
          ) : compareQuery.error ? (
            <StateBanner
              variant={
                compareQuery.error instanceof QuantourApiError &&
                compareQuery.error.statusCode === 422
                  ? "blocked"
                  : "warning"
              }
              title="Pairwise Comparison Blocked"
              code={
                compareQuery.error instanceof QuantourApiError
                  ? compareQuery.error.code
                  : "COMPARE_ERROR"
              }
              message={compareQuery.error.message}
            />
          ) : compareQuery.data ? (
            compareQuery.data.status !== "ok" ? (
              <StateBanner
                variant={
                  compareQuery.data.status === "blocked"
                    ? "blocked"
                    : "insufficient_data"
                }
                title={`Comparison ${compareQuery.data.status}`}
                code={compareQuery.data.diagnostics?.[0]?.code}
                message={
                  compareQuery.data.diagnostics?.[0]?.message ??
                  `Unable to compare ${getCompanyName(effectiveCompanyA)} vs ${getCompanyName(effectiveCompanyB)} in scope '${scopeGroup}' at ${periodId}.`
                }
              />
            ) : (
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-3">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Baseline ({getCompanyShortName(effectiveCompanyA)})
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      compareQuery.data.value_a,
                      compareQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-3">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Comparison ({getCompanyShortName(effectiveCompanyB)})
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      compareQuery.data.value_b,
                      compareQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-white p-3">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Absolute Delta (B − A)
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatMetricValue(
                      compareQuery.data.abs_change,
                      compareQuery.data.unit,
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-white p-3">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Relative Change (%)
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-[#0F172A] tabular-nums">
                    {formatPctChange(compareQuery.data.pct_change)}
                  </div>
                </div>
                <div className="rounded border border-[#E2E8F0] bg-white p-3">
                  <div className="text-[10px] font-semibold text-[#475569] uppercase">
                    Point Delta (pp / bps)
                  </div>
                  <div className="mt-1 font-mono text-xs font-semibold text-[#0F172A] tabular-nums">
                    {compareQuery.data.pp_change !== null &&
                    compareQuery.data.pp_change !== undefined
                      ? `${formatPpChange(compareQuery.data.pp_change)} (${formatBpsChange(compareQuery.data.bps_change)})`
                      : "N/A (level metric)"}
                  </div>
                </div>
                <div className="flex items-center justify-center rounded border border-[#E2E8F0] bg-slate-50/50 p-3">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      openEvidence({
                        kind: "sources",
                        title: `Head-to-Head: ${getCompanyShortName(effectiveCompanyA)} vs ${getCompanyShortName(effectiveCompanyB)}`,
                        subtitle: `${effectiveMetricId} · ${periodId} · ${compareQuery.data?.reporting_scope ?? scopeGroup}`,
                        formula: compareQuery.data?.formula,
                        sources: compareQuery.data?.sources ?? [],
                        diagnostics: compareQuery.data?.diagnostics,
                        limitations: compareQuery.data?.limitations,
                      })
                    }
                    className="w-full gap-1.5 bg-white"
                  >
                    <FileSearch className="size-3.5" />
                    <span>Evidence</span>
                  </Button>
                </div>
              </div>
            )
          ) : null}
        </CardContent>
      </Card>

      {/* Comparability Diagnostics Panel */}
      <DiagnosticsPanel
        diagnostics={combinedDiagnostics}
        limitations={combinedLimitations}
      />
    </div>
  );
}
