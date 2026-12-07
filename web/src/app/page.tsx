"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertCircle,
  ArrowUpRight,
  FileSearch,
} from "lucide-react";
import {
  buildTimeSeriesFromGrowth,
  buildTimeSeriesFromIndexed,
  TimeSeriesChart,
} from "@/components/charts/TimeSeriesChart";
import { MarketShareChart } from "@/components/charts/MarketShareChart";
import { BankingOverviewView } from "@/components/banking/BankingOverviewView";
import { RegulatoryCoverageView, RegulatoryScopeLinks } from "@/components/telecom/RegulatoryCoverageView";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { KpiCard } from "@/components/common/KpiCard";
import { ComparePeersLink, IndexToggle, InspectPeerButton, MetricSelect, OverviewHeader, OverviewNotice, OverviewSections } from "@/components/common/MarketOverview";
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

const TREND_METRIC_OPTIONS = [
  { id: "revenue", label: "Operating Revenue", unit: "INR_CRORE" },
  { id: "ebitda_margin", label: "EBITDA Margin", unit: "PERCENT" },
  { id: "arpu", label: "Mobile ARPU", unit: "INR_PER_USER_MONTH" },
  { id: "subscribers", label: "Subscribers", unit: "MILLION_SUBSCRIBERS" },
] as const satisfies ReadonlyArray<{ id: OverviewTrendMetric; label: string; unit: string }>;

const SNAPSHOT_METRIC_OPTIONS = [
  { id: "revenue", label: "Revenue" },
  { id: "ebitda", label: "EBITDA" },
  { id: "ebitda_margin", label: "EBITDA Margin" },
  { id: "arpu", label: "ARPU" },
  { id: "subscribers", label: "Subscribers" },
] as const;

export default function MarketOverviewPage() {
  const { industryId, periodId, scopeGroup, buildHref } = useGlobalFilters();
  if (industryId === "banking") {
    return <BankingOverviewView {...{ industryId, periodId, scopeGroup, buildHref }} />;
  }
  if (scopeGroup === "trai_regulatory_mobile" || scopeGroup === "trai_regulatory_rural_wireless") {
    return <RegulatoryCoverageView key={scopeGroup} scopeGroup={scopeGroup} />;
  }
  return <TelecomOverviewView />;
}

function TelecomOverviewView() {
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
  const isSyntheticActive = Boolean(
    activeMeta?.is_synthetic_demo ??
      healthQuery.data?.is_synthetic_demo ??
      (isStaticFallbackActive && staticFallback?.is_synthetic_demo),
  );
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
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => (
          <div className="flex items-center gap-2">
            <span aria-label={`Rank ${row.original.rank}`} className="w-3 shrink-0 text-[10px] text-slate-500 tabular-nums">{row.original.rank}</span>
            <span aria-hidden="true" className="size-2 shrink-0 rounded-full" style={{ backgroundColor: getCompanyColor(row.original.company_id) }} />
            <div className="leading-tight">
              <Link href={buildHref("/companies", { company: row.original.company_id, reporting_scope: row.original.reporting_scope })} className="text-xs font-semibold text-[#172840] hover:text-cobalt hover:underline">
                {getCompanyName(row.original.company_id, row.original.company_name)}
              </Link>
              <div className="mt-1 text-[10px] text-slate-500">{row.original.reporting_scope.replaceAll("_", " ")}</div>
            </div>
          </div>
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
        header: "vs. peers",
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
        header: "",
        enableSorting: false,
        meta: { align: "right" },
        cell: ({ row }) => (
          <InspectPeerButton
            name={getCompanyName(row.original.company_id)}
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
          />
        ),
      },
    ],
    [buildHref, openEvidence],
  );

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
      <OverviewHeader
        title="Indian Telecom Market Overview"
        summary="Quarterly results for Jio, Airtel and Vodafone Idea. Totals cover the selected peers."
        period={formatPeriodShort(overview.period_id, isStaticFallbackActive ? null : selectedPeriodProfile?.fiscal_period_code)}
        scope={getScopeGroupLabel(overview.scope_group)}
        analystHref={buildHref("/analyst")}
        actions={
          <MethodologyPopover
            title="Telecom coverage"
            triggerLabel="Coverage"
            methodology={kpis.covered_market_label}
            scopeLabel={getScopeGroupLabel(overview.scope_group)}
            limitations={overview.limitations}
            sourcesCount={overview.sources?.length}
            onInspectSources={() => openEvidence({
              kind: "sources",
              title: "Telecom overview sources",
              sources: overview.sources ?? [],
              limitations: overview.limitations,
            })}
          />
        }
      />

      {(isStaticFallbackActive || isSyntheticActive) && (
        <OverviewNotice onRetry={isStaticFallbackActive ? () => void overviewQuery.refetch() : undefined}>
          <strong>{isSyntheticActive ? "Synthetic data." : "Saved real-data preview."}</strong>{" "}
          {isStaticFallbackActive
            ? `Showing the saved ${formatPeriodShort(overview.period_id)} ${isSyntheticActive ? "preview" : "real warehouse snapshot"} while the data service reconnects.`
            : "The figures in this demo are illustrative."}
        </OverviewNotice>
      )}
      {isIsolatedScope && !isStaticFallbackActive && (
        <OverviewNotice>{scopeMeta?.description ?? "The selected scope has limited peer coverage."}</OverviewNotice>
      )}

      <OverviewSections sectorLabel="Market share" />

      <section
        id="financials"
        aria-label="Executive Market KPIs"
        className="grid scroll-mt-24 grid-cols-2 gap-px overflow-hidden rounded-lg border border-[#dce3ed] bg-[#dce3ed] xl:grid-cols-4"
      >
        {/* 1. Covered Peer Operating Revenue */}
        <KpiCard
          overview
          label="Operating revenue"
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
              ? `${revAgg.company_count} covered ${revAgg.company_count === 1 ? "operator" : "operators"} · ${revenueCompaniesList}`
              : "Unavailable for this scope"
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
          overview
          label="EBITDA"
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
          subtext="Margin weighted by revenue"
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

        <KpiCard
          overview
          label="Mobile ARPU"
          value={formatArpu(arpuBench.aggregate.weighted_mean ?? arpuBench.aggregate.unweighted_mean, 1)}
          delta={`${arpuBench.aggregate.company_count} comparable operators`}
          subtext={jplRef ? `Jio Platforms reference · ${formatArpu(jplRef.value, 1)}` : "Average monthly revenue per user"}
          formula={arpuBench.formula}
          methodology="India mobile ARPU uses comparable operators only. Jio Platforms consolidated ARPU is a separate reference and is excluded from the comparison."
          scopeLabel={arpuBench.scope_group ?? scopeGroup}
          limitations={arpuBench.limitations}
          sourcesCount={(arpuBench.sources?.length ?? 0) + (jplRef?.sources?.length ?? 0)}
          onInspectEvidence={() => openEvidence({
            kind: "sources",
            title: `ARPU comparison and Jio Platforms reference (${overview.period_id})`,
            formula: arpuBench.formula,
            sources: [...(arpuBench.sources ?? []), ...(jplRef?.sources ?? [])],
            diagnostics: arpuBench.diagnostics,
            limitations: arpuBench.limitations,
          })}
        />

        {/* 4. TRAI HHI Concentration */}
        <KpiCard
          overview
          label="Market concentration (HHI)"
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
              : "Unavailable"
          }
          delta={
            selectedHhi?.status === "ok"
              ? `Cov ${formatPercent(selectedHhi.covered_share_sum, 1)}`
              : latestValidHhi
                ? `Last verified · ${formatPeriodShort(latestValidHhi.period)} · ${formatHhi(latestValidHhi.hhi_lower_bound, 0)}–${formatHhi(latestValidHhi.hhi_upper_bound, 0)}`
                : "Coverage Gate"
          }
          subtext={selectedHhi?.status === "ok" ? selectedHhi.concentration_band : "Comparable TRAI shares unavailable"}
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
                "HHI requires comparable national TRAI shares. The December 2025 Airtel M2M break remains excluded.",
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
      <section aria-label="Trends and peer rankings" className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="min-w-0 xl:col-span-7">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 px-4 py-3.5 sm:px-5">
            <div>
              <CardTitle className="text-[15px]">Quarterly performance</CardTitle>
              <CardDescription>Reported results by operator</CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <MetricSelect label="Trend metric" value={trendMetric} options={TREND_METRIC_OPTIONS} onChange={setTrendMetric} />
              <IndexToggle indexed={trendIndexed} onChange={setTrendIndexed} />
            </div>
          </CardHeader>
          <CardContent>
            {trendIndexed && indexedTimeseriesQuery.isLoading ? (
              <LoadingBlock title="Computing Base-100 trajectories…" rows={4} />
            ) : trendSeries.length === 0 ? (
              <StateBanner
                variant="insufficient_data"
                title="No historical series in selected scope"
                message={`There are no reported ${activeTrendOption.label.toLowerCase()} values for this scope.`}
              />
            ) : (
              <TimeSeriesChart
                calendar={periodsQuery.data?.items ?? staticFallback?.periods?.telecom?.items ?? []}
                series={trendSeries}
                unit={activeTrendOption?.unit ?? "UNKNOWN"}
                isIndexed={trendIndexed}
                height={300}
                ariaLabel={`${activeTrendOption.label} by quarter`}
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

        <Card className="flex min-w-0 flex-col xl:col-span-5">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 px-4 py-3.5 sm:px-5">
            <div>
              <CardTitle className="text-[15px]">Peer rankings</CardTitle>
              <CardDescription>{formatPeriodShort(overview.period_id)} · {getScopeGroupShortLabel(overview.scope_group)}</CardDescription>
            </div>
            <MetricSelect label="Peer ranking metric" value={snapshotMetric} options={SNAPSHOT_METRIC_OPTIONS} onChange={setSnapshotMetric} />
          </CardHeader>
          <CardContent className="flex-1 space-y-3 px-0 py-0">
            {snapshotBenchmarkQuery.isLoading ? (
              <div className="p-4"><LoadingBlock rows={3} /></div>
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
                  className="border-0 rounded-none"
                  emptyMessage="No comparable companies for this metric and quarter."
                />
                {snapshotBenchmarkQuery.data?.aggregate ? (
                  <div className="mx-4 flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded border border-[#e4eaf3] bg-[#f7f9fd] px-3 py-2 text-[11px]">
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
          <div className="mt-3 flex items-center justify-end border-t border-[#e2e8f0] px-4 py-3 sm:px-5">
            <ComparePeersLink href={buildHref("/benchmarking", { metric: snapshotMetric })} />
          </div>
        </Card>
      </section>

      {/* TRAI Market Share + Uncovered Residual + Bounded HHI */}
      <Card id="market-context" className="scroll-mt-24">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Wireless market share
            </CardTitle>
            <CardDescription>
              TRAI shares for tracked operators and the rest of the market
            </CardDescription>
          </div>
          <CardAction>
            <MethodologyPopover
              title="TRAI Market Share & Bounded HHI"
              formula={
                latestValidHhi?.formula ??
                "HHI_lower = sum(s_i^2); HHI_upper = sum(s_i^2) + uncovered^2"
              }
              methodology="Shares use the full national mobile and fixed wireless market. December 2025 Airtel figures carry an M2M comparability break. The September 2026 quarterly report supersedes the earlier press-release estimates."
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
        <CardContent className="space-y-4">
          <RegulatoryScopeLinks current={scopeGroup} />
          <MarketShareChart data={overview.trai_market_share} />
        </CardContent>
      </Card>

      {/* Top Deterministic Research Insights */}
      <Card id="research-highlights" className="scroll-mt-24">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Research highlights
            </CardTitle>
            <CardDescription>
              Notable changes with links to the underlying filings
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
      <div id="data-coverage" className="scroll-mt-24 rounded-lg border border-[#E2E8F0] bg-white px-4 py-3">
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
      <section id="dashboard-guide" aria-label="Dashboard guide" className="scroll-mt-24">
        <RecruiterDemoBar
          industryId={industryId}
          buildHref={buildHref}
          deploymentMode={activeMeta?.deployment_mode}
          deploymentPolicy={activeMeta?.deployment_policy ?? staticFallback?.deployment_policy}
          dataOrigin={activeMeta?.data_origin ?? staticFallback?.data_origin}
          isSyntheticDemo={isSyntheticActive}
          ragRetrievalMode={healthQuery.data?.rag_retrieval_mode}
          periodCount={activeMeta?.period_span?.period_count ?? 6}
        />
      </section>
    </div>
  );
}
