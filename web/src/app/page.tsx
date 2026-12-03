"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertCircle,
  ArrowUpRight,
  FileSearch,
  Layers,
  ShieldAlert,
} from "lucide-react";
import {
  buildTimeSeriesFromGrowth,
  buildTimeSeriesFromIndexed,
  TimeSeriesChart,
} from "@/components/charts/TimeSeriesChart";
import { MarketShareChart } from "@/components/charts/MarketShareChart";
import { BankingOverviewView } from "@/components/banking/BankingOverviewView";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { KpiCard } from "@/components/common/KpiCard";
import { MethodologyPopover } from "@/components/common/MethodologyPopover";
import { RecruiterDemoBar } from "@/components/common/RecruiterDemoBar";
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
  useBenchmarks,
  useCompanies,
  useDatasetMeta,
  useHealth,
  useMarketOverview,
  usePeriods,
  useTimeseries,
} from "@/lib/api/queries";
import type { MarketOverviewResponse, PeerRankEntryModel } from "@/lib/api/types";
import { loadStaticOverviewSnapshot, type StaticOverviewSnapshot } from "@/lib/staticFallback";
import {
  COMPANY_SHORT_NAMES,
  getCompanyColor,
  getCompanyName,
  getScopeGroupLabel,
  getScopeGroupShortLabel,
  SCOPE_GROUP_METADATA,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import {
  formatArpu,
  formatHhi,
  formatInrCrore,
  formatMetricValue,
  formatPctChange,
  formatPercent,
  formatPeriodShort,
  formatPpChange,
  formatSubscribers,
} from "@/lib/format";
import { cn } from "@/lib/utils";

type OverviewTrendMetric = "revenue" | "ebitda_margin" | "arpu" | "subscribers";

const TREND_METRIC_OPTIONS: Array<{
  id: OverviewTrendMetric;
  label: string;
  unit: string;
}> = [
  { id: "revenue", label: "Operating Revenue", unit: "INR_CRORE" },
  { id: "ebitda_margin", label: "EBITDA Margin", unit: "PERCENT" },
  { id: "arpu", label: "Mobile ARPU", unit: "INR_PER_USER_MONTH" },
  { id: "subscribers", label: "Subscribers", unit: "MILLION_SUBSCRIBERS" },
];

const SNAPSHOT_METRIC_OPTIONS = [
  { id: "revenue", label: "Revenue" },
  { id: "ebitda", label: "EBITDA" },
  { id: "ebitda_margin", label: "EBITDA Margin" },
  { id: "arpu", label: "ARPU" },
  { id: "subscribers", label: "Subscribers" },
] as const;

export default function MarketOverviewPage() {
  const { industryId, periodId, scopeGroup, buildHref } = useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();

  const [trendMetric, setTrendMetric] =
    useState<OverviewTrendMetric>("revenue");
  const [trendIndexed, setTrendIndexed] = useState(false);
  const [snapshotMetric, setSnapshotMetric] = useState<string>("revenue");

  const overviewQuery = useMarketOverview(
    {
      industry_id: industryId,
      period_id: periodId,
      scope_group: scopeGroup,
    },
    { enabled: industryId !== "banking" },
  );
  const healthQuery = useHealth();
  const datasetMetaQuery = useDatasetMeta();
  const companiesQuery = useCompanies(industryId);
  const periodsQuery = usePeriods(industryId);
  const [staticFallback, setStaticFallback] = useState<StaticOverviewSnapshot | null>(null);

  useEffect(() => {
    if (industryId === "banking" || !overviewQuery.isError) return;
    let active = true;
    void loadStaticOverviewSnapshot().then((snap) => {
      if (active && snap?.telecom_overview) {
        setStaticFallback(snap);
      }
    });
    return () => {
      active = false;
    };
  }, [industryId, overviewQuery.isError]);

  const snapshotBenchmarkQuery = useBenchmarks(
    {
      industry_id: industryId,
      metric_id: snapshotMetric,
      period_id: periodId,
      scope_group: scopeGroup,
      include_sum: false,
      strict: false,
    },
    { enabled: industryId !== "banking" && Boolean(industryId && periodId) },
  );

  const indexedTimeseriesQuery = useTimeseries(
    {
      industry_id: industryId,
      metric_id: trendMetric,
      scope_group: scopeGroup,
    },
    { enabled: industryId !== "banking" && trendIndexed },
  );

  const fallbackOverview =
    !overviewQuery.data && overviewQuery.isError
      ? (staticFallback?.telecom_overview as MarketOverviewResponse | null | undefined)
      : null;
  const overview = overviewQuery.data ?? fallbackOverview ?? undefined;
  const isStaticFallbackActive = !overviewQuery.data && Boolean(fallbackOverview);
  const activeMeta = datasetMetaQuery.data ?? staticFallback?.dataset_meta;
  const scopeMeta = SCOPE_GROUP_METADATA[scopeGroup];
  const isIsolatedScope = scopeMeta ? !scopeMeta.peerComparable : false;

  const selectedPeriodProfile = useMemo(
    () => periodsQuery.data?.items.find((p) => p.period_id === periodId),
    [periodsQuery.data, periodId],
  );

  const trendSeries = useMemo(() => {
    if (trendIndexed) {
      const indexed = indexedTimeseriesQuery.data?.indexed_series ?? [];
      return buildTimeSeriesFromIndexed(indexed);
    }
    const rawHist = overview?.historical_series;
    if (!rawHist) return [];
    const selectedRaw =
      trendMetric === "revenue"
        ? (rawHist.revenue ?? [])
        : trendMetric === "ebitda_margin"
          ? (rawHist.ebitda_margin ?? [])
          : trendMetric === "arpu"
            ? (rawHist.arpu ?? [])
            : (rawHist.subscribers ?? []);
    return buildTimeSeriesFromGrowth(selectedRaw);
  }, [trendIndexed, indexedTimeseriesQuery.data, overview, trendMetric]);

  const activeTrendOption =
    TREND_METRIC_OPTIONS.find((m) => m.id === trendMetric) ??
    TREND_METRIC_OPTIONS[0];

  const snapshotColumns = useMemo<ColumnDef<PeerRankEntryModel>[]>(
    () => [
      {
        accessorKey: "rank",
        header: "Rank",
        cell: ({ row }) => (
          <span className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-[#E2E8F0] bg-slate-50 px-1.5 font-mono text-[11px] font-semibold text-[#0F172A]">
            #{row.original.rank}
          </span>
        ),
      },
      {
        accessorKey: "company_name",
        header: "Operator",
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
        accessorKey: "pct_vs_peer_mean",
        header: "vs. Peer Mean",
        meta: { align: "right" },
        cell: ({ row }) => {
          const pct = row.original.pct_vs_peer_mean;
          const isMargin = row.original.unit === "PERCENT";
          if (isMargin) {
            return (
              <span className="font-mono text-xs text-[#475569]">
                {formatPpChange(row.original.delta_vs_peer_mean)}
              </span>
            );
          }
          return (
            <span
              className={cn(
                "font-mono text-xs",
                pct !== null && pct !== undefined && pct > 0
                  ? "text-emerald-700"
                  : pct !== null && pct !== undefined && pct < 0
                    ? "text-rose-700"
                    : "text-[#475569]",
              )}
            >
              {formatPctChange(pct)}
            </span>
          );
        },
      },
      {
        id: "evidence",
        header: "Lineage",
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
            <span>Evidence</span>
          </Button>
        ),
      },
    ],
    [openEvidence],
  );

  if (industryId === "banking") {
    return (
      <BankingOverviewView
        industryId={industryId}
        periodId={periodId}
        scopeGroup={scopeGroup}
        buildHref={buildHref}
      />
    );
  }

  if (overviewQuery.isLoading) {
    return (
      <div className="space-y-4">
        <LoadingBlock
          title="Loading Market Overview workspace (free-tier public backends may take 30–60s to wake on cold start)…"
          rows={4}
        />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          <LoadingBlock rows={2} />
          <LoadingBlock rows={2} />
          <LoadingBlock rows={2} />
          <LoadingBlock rows={2} />
        </div>
      </div>
    );
  }

  if (!overview) {
    const err = overviewQuery.error;
    return (
      <div className="space-y-4">
        <StateBanner
          variant="error"
          title="Unable to load Market Overview"
          code={err?.code ?? "OVERVIEW_FETCH_FAILED"}
          message={
            err?.message ??
            "Ensure the read-only Quantour FastAPI service is running and reachable."
          }
          actionLabel="Retry"
          onAction={() => overviewQuery.refetch()}
        />
        {err?.diagnostics && err.diagnostics.length > 0 ? (
          <DiagnosticsPanel diagnostics={err.diagnostics} />
        ) : null}
      </div>
    );
  }

  const kpis = overview.headline_kpis;
  const revAgg = kpis.revenue_aggregate;
  const ebitdaAgg = kpis.ebitda_aggregate;
  const marginWeighted = kpis.ebitda_margin_weighted;
  const ebitdaLimitations = [...new Set([
    ...(ebitdaAgg.limitations ?? []),
    ...(marginWeighted.limitations ?? []),
  ])];
  const arpuBench = kpis.arpu_benchmark;
  const jplRef = kpis.jpl_reference_arpu;

  const selectedHhi = overview.trai_market_share.hhi_concentration?.find(
    (h) => h.period === periodId,
  );
  const latestValidHhi = overview.trai_market_share.latest_valid_hhi;
  const hhiEvidence = [selectedHhi];
  if (latestValidHhi && selectedHhi?.period !== latestValidHhi.period) {
    hhiEvidence.push(latestValidHhi);
  }
  const hhiSources = hhiEvidence.flatMap((result) => result?.sources ?? []);
  const hhiLimitations = [...new Set(hhiEvidence.flatMap((result) => result?.limitations ?? []))];

  const revenueCompaniesList = (revAgg.companies ?? [])
    .map((c) => COMPANY_SHORT_NAMES[c] ?? c)
    .join(", ");

  const ebitdaMarginWeightsText = Object.entries(
    marginWeighted.weights_used ?? {},
  )
    .map(
      ([c, w]) =>
        `${COMPANY_SHORT_NAMES[c] ?? c}: ${formatInrCrore(w, 0)}`,
    )
    .join(" · ");

  const coverageCounts = overview.coverage_summary.counts_by_status ?? {};

  return (
    <div className="space-y-5">
      <RecruiterDemoBar
        industryId={industryId}
        buildHref={buildHref}
        deploymentMode={activeMeta?.deployment_mode}
        dataOrigin={activeMeta?.data_origin}
        isSyntheticDemo={Boolean(activeMeta?.is_synthetic_demo || isStaticFallbackActive)}
        ragRetrievalMode={healthQuery.data?.rag_retrieval_mode ?? (isStaticFallbackActive ? "bm25_only" : undefined)}
        periodCount={activeMeta?.period_span?.period_count ?? 6}
      />

      {isStaticFallbackActive || activeMeta?.is_synthetic_demo ? (
        <StateBanner
          variant="warning"
          title={
            isStaticFallbackActive
              ? "Live Backend Offline / Waking Up — Showing Synthetic Demonstration Preview"
              : "Synthetic Demonstration Dataset Active"
          }
          code="SYNTHETIC_DEMO"
          message={
            isStaticFallbackActive
              ? "Could not reach the live FastAPI backend. Rendering bundled illustrative synthetic preview figures (NOT actual corporate disclosures)."
              : (activeMeta?.public_warning ??
                  "Displaying explicitly labelled SYNTHETIC DEMONSTRATION figures (no third-party restricted corporate disclosures exposed).")
          }
          actionLabel={isStaticFallbackActive ? "Retry Live API" : undefined}
          onAction={isStaticFallbackActive ? () => void overviewQuery.refetch() : undefined}
        />
      ) : null}

      {/* Page Title & Metadata Strip */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-base font-semibold tracking-tight text-[#0F172A] sm:text-lg">
              Indian Telecom Market Overview
            </h1>
            <Badge variant="primary" className="font-mono text-[11px]">
              {formatPeriodShort(
                periodId,
                selectedPeriodProfile?.fiscal_period_code,
              )}{" "}
              · {periodId}
            </Badge>
            <Badge
              variant={isIsolatedScope ? "warning" : "outline"}
              className="text-[11px]"
            >
              {getScopeGroupLabel(scopeGroup)}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#475569]">
            Scope-isolated sector KPIs, historical operator trajectories, TRAI
            wireless concentration, and deterministic evidence-backed findings.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" className="font-mono text-[10px]">
            Dataset {overview.dataset_version.slice(0, 10)}
          </Badge>
          <Badge variant="outline" className="font-mono text-[10px]">
            {companiesQuery.data?.total ?? 3} Tracked Operators
          </Badge>
          <Button asChild variant="outline" size="xs">
            <Link href={buildHref("/benchmarking")}>
              <span>Open Benchmarking</span>
              <ArrowUpRight className="size-3" />
            </Link>
          </Button>
        </div>
      </div>

      {/* Explicit Scope & Coverage Boundary Disclosure Bar */}
      <div className="rounded-md border border-[#E2E8F0] bg-white px-3.5 py-2.5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="warning" className="gap-1 font-mono text-[10px]">
              <Layers className="size-3" />
              <span>is_full_market_total = false</span>
            </Badge>
            <span className="font-medium text-[#0F172A]">
              Covered peers in the selected scope
            </span>
            <span className="text-[#475569]">
              {kpis.covered_market_label}
            </span>
          </div>
          <span className="font-mono text-[10px] text-[#475569]">
            TRAI denominator: all wireless subscriptions
          </span>
        </div>
        {isIsolatedScope ? (
          <div className="mt-2 flex items-center gap-2 rounded border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-950">
            <ShieldAlert className="size-3.5 shrink-0 text-amber-700" />
            <span>
              Active global scope{" "}
              <code className="font-mono font-semibold">{scopeGroup}</code> is
              an isolated perimeter ({scopeMeta?.description}). Multi-peer
              aggregates may show partial or single-company coverage.
            </span>
          </div>
        ) : null}
      </div>

      {/* 4 Executive KPI Cards */}
      <section
        aria-label="Executive Market KPIs"
        className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-4"
      >
        {/* 1. Covered Peer Operating Revenue */}
        <KpiCard
          label="Covered Peer Operating Revenue"
          badge={`${revAgg.company_count} covered ${revAgg.company_count === 1 ? "operator" : "operators"}`}
          badgeVariant="primary"
          value={
            revAgg.status === "ok"
              ? formatInrCrore(revAgg.aggregate_sum, 0)
              : "—"
          }
          delta={
            revAgg.unweighted_mean !== null &&
            revAgg.unweighted_mean !== undefined
              ? `Mean ${formatInrCrore(revAgg.unweighted_mean, 0)}`
              : revAgg.median !== null && revAgg.median !== undefined
                ? `Median ${formatInrCrore(revAgg.median, 0)}`
                : undefined
          }
          deltaTone="neutral"
          subtext={
            revAgg.company_count > 0
              ? `Sum of ${revAgg.company_count} covered ${revAgg.company_count === 1 ? "peer" : "peers"} (${revenueCompaniesList}); excludes BSNL/MTNL`
              : "No peer-comparable revenue observations in active scope"
          }
          scopeLabel={`scope_group: ${revAgg.scope_group || scopeGroup}`}
          formula={revAgg.formula}
          methodology="Flow-sum of covered operators strictly within the selected scope_group. Never labeled as 100% total industry revenue."
          limitations={revAgg.limitations}
          sourcesCount={revAgg.sources?.length}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `Covered Peer Operating Revenue (${periodId})`,
              subtitle: kpis.covered_market_label,
              formula: revAgg.formula,
              methodology:
                "Additive quarterly flow sum across covered operators inside identical scope_group, currency (INR), and unit (INR_CRORE).",
              sources: revAgg.sources ?? [],
              diagnostics: revAgg.diagnostics,
              limitations: revAgg.limitations,
            })
          }
        />

        {/* 2. Covered Peer EBITDA & Weighted Margin */}
        <KpiCard
          label="Covered Peer EBITDA & Margin"
          badge="Rev-Weighted"
          badgeVariant="secondary"
          value={
            ebitdaAgg.status === "ok"
              ? formatInrCrore(ebitdaAgg.aggregate_sum, 0)
              : "—"
          }
          delta={
            marginWeighted.weighted_mean !== null &&
            marginWeighted.weighted_mean !== undefined
              ? `${formatPercent(marginWeighted.weighted_mean, 2)} Margin`
              : undefined
          }
          deltaTone="neutral"
          subtext={
            ebitdaMarginWeightsText
              ? `Weights (revenue): ${ebitdaMarginWeightsText}`
              : "Revenue-weighted EBITDA margin across covered peers"
          }
          scopeLabel={`scope_group: ${marginWeighted.scope_group || scopeGroup}`}
          formula={marginWeighted.formula}
          methodology="Covered EBITDA sum (INR Cr) paired with revenue-weighted EBITDA margin (%) rather than an unweighted mean."
          limitations={ebitdaLimitations}
          sourcesCount={
            (ebitdaAgg.sources?.length ?? 0) +
            (marginWeighted.sources?.length ?? 0)
          }
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `Covered Peer EBITDA & Weighted Margin (${periodId})`,
              subtitle: `Weights: ${ebitdaMarginWeightsText || "revenue"}`,
              formula: `${ebitdaAgg.formula} | ${marginWeighted.formula}`,
              methodology:
                "EBITDA margin is non-additive and aggregated strictly via operating revenue weights across comparable peers.",
              sources: [
                ...(ebitdaAgg.sources ?? []),
                ...(marginWeighted.sources ?? []),
              ],
              diagnostics: [
                ...(ebitdaAgg.diagnostics ?? []),
                ...(marginWeighted.diagnostics ?? []),
              ],
              limitations: ebitdaLimitations,
            })
          }
        />

        {/* 3. Comparable ARPU Benchmark + Isolated Jio JPL Callout */}
        <div className="flex flex-col justify-between gap-2.5 rounded-md border border-[#E2E8F0] bg-white p-3.5">
          <div className="flex items-start justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                Comparable ARPU Benchmark
              </span>
              <Badge variant="outline" className="text-[10px]">
                {arpuBench.aggregate.company_count} Peers
              </Badge>
            </div>
            <MethodologyPopover
              title="Comparable ARPU Benchmark"
              formula={arpuBench.formula}
              methodology="Subscriber-weighted ARPU across India-only mobile perimeters (Airtel India Mobile + Vi Consolidated India). Jio JPL Consolidated ARPU is intentionally isolated below."
              scopeLabel={arpuBench.scope_group ?? scopeGroup}
              limitations={arpuBench.limitations}
              sourcesCount={arpuBench.sources?.length}
              onInspectSources={() =>
                openEvidence({
                  kind: "sources",
                  title: `ARPU Benchmark & JPL Isolation (${periodId})`,
                  formula: arpuBench.formula,
                  methodology:
                    "Jio Platforms Ltd (jpl_digital_consolidated) ARPU includes digital platforms and FTTH; RJIL standalone does not disclose ARPU separately.",
                  sources: [
                    ...(arpuBench.sources ?? []),
                    ...(jplRef?.sources ?? []),
                  ],
                  diagnostics: arpuBench.diagnostics,
                  limitations: arpuBench.limitations,
                })
              }
              triggerLabel=""
            />
          </div>

          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div className="font-mono text-xl font-semibold tracking-tight text-[#0F172A] tabular-nums">
              {formatArpu(
                arpuBench.aggregate.weighted_mean ??
                  arpuBench.aggregate.unweighted_mean,
                1,
              )}
            </div>
            <span className="rounded border border-[#E2E8F0] bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-[#475569] tabular-nums">
              {(arpuBench.rankings ?? [])
                .map(
                  (r) =>
                    `${COMPANY_SHORT_NAMES[r.company_id] ?? r.company_id} ${formatArpu(r.value, 0)}`,
                )
                .join(" · ") || "—"}
            </span>
          </div>

          {/* Explicit isolated JPL ARPU callout — NEVER mixed into india_operator_reported */}
          <div className="rounded border border-blue-200 bg-blue-50/60 px-2.5 py-1.5 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-blue-950">
                Jio JPL Isolated Reference
              </span>
              <span className="font-mono font-semibold text-[#1D4ED8] tabular-nums">
                {jplRef ? formatArpu(jplRef.value, 1) : "—"}
              </span>
            </div>
            <div className="mt-0.5 text-[10px] text-blue-900/80">
              Scope <code className="font-mono">jpl_digital_consolidated</code> —
              never blended into{" "}
              <code className="font-mono">india_operator_reported</code>
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-[#E2E8F0]/80 pt-2">
            <span className="truncate font-mono text-[10px] text-slate-500">
              weight: {arpuBench.aggregate.weight_metric_id ?? "unweighted"}
            </span>
            <Button
              variant="outline"
              size="xs"
              onClick={() =>
                openEvidence({
                  kind: "sources",
                  title: `ARPU Benchmark & JPL Isolation (${periodId})`,
                  formula: arpuBench.formula,
                  sources: [
                    ...(arpuBench.sources ?? []),
                    ...(jplRef?.sources ?? []),
                  ],
                  diagnostics: arpuBench.diagnostics,
                  limitations: arpuBench.limitations,
                })
              }
              className="h-6 gap-1 px-2 text-[11px] text-[#475569] hover:text-[#0F172A]"
            >
              <FileSearch className="size-3" />
              <span>Evidence</span>
            </Button>
          </div>
        </div>

        {/* 4. TRAI HHI Concentration */}
        <KpiCard
          label="TRAI HHI Concentration"
          badge={
            selectedHhi?.status === "ok"
              ? selectedHhi.concentration_band
              : "Gated / Quarantined"
          }
          badgeVariant={
            selectedHhi?.status === "ok" ? "destructive" : "warning"
          }
          value={
            selectedHhi?.status === "ok"
              ? `[${formatHhi(selectedHhi.hhi_lower_bound, 1)} – ${formatHhi(selectedHhi.hhi_upper_bound, 1)}]`
              : "Blocked"
          }
          delta={
            selectedHhi?.status === "ok"
              ? `Cov ${formatPercent(selectedHhi.covered_share_sum, 1)}`
              : latestValidHhi
                ? `Clean (${formatPeriodShort(latestValidHhi.period)}): ${formatHhi(latestValidHhi.hhi_lower_bound, 0)}–${formatHhi(latestValidHhi.hhi_upper_bound, 0)}`
                : "Coverage Gate"
          }
          deltaTone={selectedHhi?.status === "ok" ? "neutral" : "negative"}
          subtext={
            selectedHhi?.status === "ok"
              ? `Uncovered ~${formatPercent(selectedHhi.uncovered_share, 1)} bounded between atomistic & monopolistic extremes`
              : (selectedHhi?.diagnostics?.[0]?.message ??
                `${periodId} TRAI shares are quarantined; clean HHI shown from ${latestValidHhi?.period ?? "prior quarter"}.`)
          }
          scopeLabel="scope_group: trai_regulatory_wireless"
          formula={
            selectedHhi?.formula ??
            latestValidHhi?.formula ??
            "HHI_lower = sum(s_i^2); HHI_upper = sum(s_i^2) + uncovered^2"
          }
          methodology="Bounded Herfindahl-Hirschman Index computed only when valid covered share >= 80% and zero operator shares are quarantined."
          limitations={hhiLimitations}
          sourcesCount={hhiSources.length}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `TRAI Market Share & HHI (${periodId})`,
              formula:
                selectedHhi?.formula ??
                latestValidHhi?.formula ??
                "HHI_lower / HHI_upper",
              methodology:
                "Gated HHI blocks calculation whenever operator shares are quarantined (e.g. 2025-Q4 M2M shift or 2026-Q3 provisional Press Release 140).",
              sources: hhiSources,
              diagnostics:
                selectedHhi?.diagnostics ??
                overview.trai_market_share.diagnostics,
              limitations: hhiLimitations,
            })
          }
        />
      </section>

      {/* Historical Industry Trends + Cross-Sectional Peer Snapshot */}
      <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-7">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>Historical Operator Trajectories</CardTitle>
              <CardDescription>
                Null-preserving quarterly trends inside{" "}
                <span className="font-mono">
                  {getScopeGroupShortLabel(scopeGroup)}
                </span>{" "}
                (gaps never zero-filled)
              </CardDescription>
            </div>
            <CardAction className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setTrendIndexed(false)}
                  className={cn(
                    "cursor-pointer rounded-sm px-2 py-0.5 font-medium transition-colors",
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
                    "cursor-pointer rounded-sm px-2 py-0.5 font-medium transition-colors",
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
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {TREND_METRIC_OPTIONS.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setTrendMetric(m.id)}
                  className={cn(
                    "cursor-pointer rounded border px-2.5 py-1 text-xs font-medium transition-colors",
                    trendMetric === m.id
                      ? "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                      : "border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {trendIndexed && indexedTimeseriesQuery.isLoading ? (
              <LoadingBlock title="Computing Base-100 trajectories…" rows={4} />
            ) : trendSeries.length === 0 ? (
              <StateBanner
                variant="insufficient_data"
                title="No historical series in selected scope"
                message={`No valid observations found for ${activeTrendOption?.label ?? trendMetric} under scope_group '${scopeGroup}'.`}
              />
            ) : (
              <TimeSeriesChart
                calendar={periodsQuery.data?.items ?? staticFallback?.periods?.telecom?.items ?? []}
                series={trendSeries}
                unit={activeTrendOption?.unit ?? "UNKNOWN"}
                isIndexed={trendIndexed}
                height={300}
                onPointClick={(pt) => {
                  if (pt.companyId) {
                    openEvidence({
                      kind: "slice",
                      title: `${getCompanyName(pt.companyId)} · ${trendMetric} (${pt.period})`,
                      companyId: pt.companyId,
                      periodId: pt.period,
                      metricId: trendMetric,
                      reportingScope: pt.reportingScope,
                      scopeGroup,
                    });
                  }
                }}
              />
            )}
          </CardContent>
        </Card>

        {/* Cross-Sectional Peer Snapshot Table */}
        <Card className="xl:col-span-5">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>
                Peer Snapshot · {formatPeriodShort(periodId)}
              </CardTitle>
              <CardDescription>
                Cross-sectional rankings inside{" "}
                <span className="font-mono">{scopeGroup}</span>
              </CardDescription>
            </div>
            <CardAction>
              <Button asChild variant="outline" size="xs">
                <Link href={buildHref("/benchmarking")}>Full Matrix</Link>
              </Button>
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-1">
              {SNAPSHOT_METRIC_OPTIONS.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setSnapshotMetric(m.id)}
                  className={cn(
                    "cursor-pointer rounded border px-2 py-0.5 text-[11px] font-medium transition-colors",
                    snapshotMetric === m.id
                      ? "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                      : "border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {snapshotBenchmarkQuery.isLoading ? (
              <LoadingBlock rows={3} />
            ) : snapshotBenchmarkQuery.isError && !isStaticFallbackActive ? (
              <StateBanner
                variant="warning"
                title="Benchmark snapshot unavailable"
                code={snapshotBenchmarkQuery.error.code}
                message={snapshotBenchmarkQuery.error.message}
              />
            ) : (
              <>
                <DataTable
                  data={
                    snapshotBenchmarkQuery.data?.rankings ??
                    (() => {
                      const map: Record<string, PeerRankEntryModel[] | undefined> = {
                        revenue: kpis.revenue_rankings,
                        ebitda_margin: kpis.ebitda_margin_rankings,
                        arpu: kpis.arpu_benchmark?.rankings,
                        subscribers: kpis.subscribers_rankings,
                      };
                      return map[snapshotMetric] ?? [];
                    })()
                  }
                  columns={snapshotColumns}
                  compact
                  emptyMessage={`No comparable peers for '${snapshotMetric}' in ${periodId} under '${scopeGroup}'.`}
                />
                {snapshotBenchmarkQuery.data?.aggregate ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#E2E8F0] bg-slate-50/70 px-3 py-2 text-[11px]">
                    <span className="text-[#475569]">
                      Peer Mean:{" "}
                      <strong className="font-mono text-[#0F172A]">
                        {formatMetricValue(
                          snapshotBenchmarkQuery.data.aggregate.unweighted_mean,
                          snapshotBenchmarkQuery.data.unit,
                        )}
                      </strong>
                    </span>
                    <span className="text-[#475569]">
                      Weighted:{" "}
                      <strong className="font-mono text-[#0F172A]">
                        {formatMetricValue(
                          snapshotBenchmarkQuery.data.aggregate.weighted_mean,
                          snapshotBenchmarkQuery.data.unit,
                        )}
                      </strong>
                    </span>
                    <span className="text-[#475569]">
                      Subs Total:{" "}
                      <strong className="font-mono text-[#0F172A]">
                        {formatSubscribers(kpis.subscribers_aggregate.aggregate_sum, 1)}
                      </strong>
                    </span>
                  </div>
                ) : null}
              </>
            )}
          </CardContent>
        </Card>
      </section>

      {/* TRAI Market Share + Uncovered Residual + Bounded HHI */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              TRAI Wireless Market Share &amp; Bounded HHI Concentration
            </CardTitle>
            <CardDescription>
              Full regulatory market shares (including the uncovered
              rest of market) with quarantined quarters flagged and HHI bounds
              gated
            </CardDescription>
          </div>
          <CardAction>
            <MethodologyPopover
              title="TRAI Market Share & Bounded HHI"
              formula={
                latestValidHhi?.formula ??
                "HHI_lower = sum(s_i^2); HHI_upper = sum(s_i^2) + uncovered^2"
              }
              methodology="Shares use TRAI total wireless subscriber denominators (never re-normalized to 100%). 2025-Q4 Airtel M2M consolidation and 2026-Q3 provisional Press Release 140 shares remain quarantined."
              scopeLabel="trai_regulatory_wireless"
              limitations={overview.trai_market_share.limitations}
              sourcesCount={overview.trai_market_share.sources?.length}
              onInspectSources={() =>
                openEvidence({
                  kind: "sources",
                  title: "TRAI Regulatory Wireless Sources",
                  sources: overview.trai_market_share.sources ?? [],
                  diagnostics: overview.trai_market_share.diagnostics,
                  limitations: overview.trai_market_share.limitations,
                })
              }
            />
          </CardAction>
        </CardHeader>
        <CardContent>
          <MarketShareChart data={overview.trai_market_share} />
        </CardContent>
      </Card>

      {/* Top Deterministic Research Insights */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Top Deterministic Research Insights ({overview.top_insights?.length ?? 0}{" "}
              of {overview.total_insights_count})
            </CardTitle>
            <CardDescription>
              Rule-based, non-causal analytical observations linked directly to
              audited primary filings
            </CardDescription>
          </div>
          <CardAction>
            <Button asChild variant="outline" size="xs">
              <Link href={buildHref("/intelligence")}>
                <span>All Insights</span>
                <ArrowUpRight className="size-3" />
              </Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          {(overview.top_insights?.length ?? 0) === 0 ? (
            <StateBanner
              variant="empty"
              title="No insights generated"
              message="No research findings end in this quarter for the selected scope."
            />
          ) : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {overview.top_insights?.map((ins) => (
                <article
                  key={ins.insight_id}
                  className="flex flex-col justify-between gap-2.5 rounded-md border border-[#E2E8F0] bg-slate-50/40 p-3"
                >
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <Badge variant="outline" className="font-mono text-[10px] uppercase">
                        {ins.category.replaceAll("_", " ")}
                      </Badge>
                      <span className="font-mono text-[10px] text-[#475569]">
                        {ins.period_range}
                      </span>
                    </div>
                    <h4 className="text-xs font-semibold leading-snug text-[#0F172A]">
                      {ins.headline}
                    </h4>
                    <p className="text-[11px] leading-relaxed text-[#475569]">
                      {ins.business_observation}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2">
                    <span className="font-mono text-[10px] text-slate-500">
                      {getCompanyName(ins.company_id)} · {ins.reporting_scope}
                    </span>
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={() =>
                        openEvidence({
                          kind: "sources",
                          title: ins.headline,
                          subtitle: `${getCompanyName(ins.company_id)} · ${ins.period_range}`,
                          formula: ins.formula,
                          methodology: ins.calculation_methodology,
                          sources: ins.sources ?? [],
                          limitations: [
                            ...(ins.limitations ?? []),
                            ins.non_causal_note,
                          ],
                        })
                      }
                      className="h-6 gap-1 bg-white text-[11px]"
                    >
                      <FileSearch className="size-3" />
                      <span>Evidence ({ins.sources?.length ?? 0})</span>
                    </Button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Data Coverage Summary & Diagnostics */}
      <div className="rounded-md border border-[#E2E8F0] bg-white px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-[#0F172A]">
              Dataset Audit Coverage:
            </span>
            <span className="font-mono text-[11px] text-[#475569] tabular-nums">
              {overview.coverage_summary.total_cells} matrix cells ·{" "}
              {overview.coverage_summary.source_provenance_count} primary filings
            </span>
            {Object.entries(coverageCounts).map(([status, count]) => (
              <Badge key={status} variant="secondary" className="font-mono text-[10px]">
                {status}: {count}
              </Badge>
            ))}
          </div>
          <Button asChild variant="outline" size="xs">
            <Link href={buildHref("/integrity")}>
              <span>Inspect Integrity Matrix</span>
              <ArrowUpRight className="size-3" />
            </Link>
          </Button>
        </div>
        <div className="mt-2 flex items-start gap-1.5 text-[11px] text-[#475569]">
          <AlertCircle className="mt-0.5 size-3.5 shrink-0 text-slate-400" />
          <span>{overview.non_causal_disclaimer}</span>
        </div>
      </div>

      <DiagnosticsPanel
        diagnostics={overview.diagnostics}
        limitations={overview.limitations}
      />
    </div>
  );
}
