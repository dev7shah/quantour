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
  useBankingOverview,
  useBenchmarks,
  useDatasetMeta,
  useHealth,
  useMetrics,
  usePeriods,
  useTimeseries,
} from "@/lib/api/queries";
import type {
  BankingOverviewResponse,
  BankingSectorContextItemModel,
  PeerRankEntryModel,
} from "@/lib/api/types";
import { loadStaticOverviewSnapshot, type StaticOverviewSnapshot } from "@/lib/staticFallback";
import {
  getCompanyColor,
  getCompanyName,
  getCompanyShortName,
  getScopeGroupLabel,
  getScopeGroupShortLabel,
  SCOPE_GROUP_METADATA,
} from "@/lib/constants";
import {
  formatInrCrore,
  formatMetricValue,
  formatPercent,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { cn } from "@/lib/utils";

type BankingTrendMetric =
  | "deposits"
  | "advances"
  | "net_interest_income"
  | "net_interest_margin"
  | "profit_after_tax"
  | "gross_npa_ratio"
  | "casa_ratio"
  | "crar"
  | "quarterly_roa";

const BANKING_TREND_OPTIONS: Array<{
  id: BankingTrendMetric;
  label: string;
  unit: string;
}> = [
  { id: "deposits", label: "Total Deposits", unit: "INR_CRORE" },
  { id: "advances", label: "Net Advances", unit: "INR_CRORE" },
  { id: "net_interest_income", label: "NII", unit: "INR_CRORE" },
  { id: "net_interest_margin", label: "NIM (%)", unit: "PERCENT" },
  { id: "profit_after_tax", label: "PAT", unit: "INR_CRORE" },
  { id: "gross_npa_ratio", label: "Gross NPA (%)", unit: "PERCENT" },
  { id: "casa_ratio", label: "CASA Ratio (%)", unit: "PERCENT" },
  { id: "crar", label: "CRAR (%)", unit: "PERCENT" },
  { id: "quarterly_roa", label: "HDFC quarterly ROA", unit: "PERCENT" },
];

const BANKING_SNAPSHOT_OPTIONS = [
  { id: "deposits", label: "Total Deposits" },
  { id: "advances", label: "Net Advances" },
  { id: "net_interest_income", label: "Net Interest Income" },
  { id: "net_interest_margin", label: "Net Interest Margin" },
  { id: "profit_after_tax", label: "Profit After Tax" },
  { id: "gross_npa_ratio", label: "Gross NPA Ratio" },
  { id: "net_npa_ratio", label: "Net NPA Ratio" },
  { id: "casa_ratio", label: "CASA Ratio" },
  { id: "credit_to_deposit_ratio", label: "Credit-to-Deposit Ratio" },
  { id: "crar", label: "CRAR (Basel III)" },
  { id: "cet1_ratio", label: "CET1 Ratio" },
  { id: "roa", label: "ROA (Annualised)" },
] as const;

const LOWER_IS_BETTER_SNAPSHOTS = new Set([
  "gross_npa_ratio",
  "net_npa_ratio",
  "cost_to_income_ratio",
  "credit_to_deposit_ratio",
]);

interface BankingOverviewViewProps {
  industryId: string;
  periodId: string;
  scopeGroup: string;
  buildHref: (
    targetPathname: string,
    extraParams?: Record<string, string | null | undefined>,
  ) => string;
}

export function BankingOverviewView({
  industryId,
  periodId,
  scopeGroup,
  buildHref,
}: BankingOverviewViewProps) {
  const { openEvidence } = useEvidenceDrawer();
  const [trendMetric, setTrendMetric] = useState<BankingTrendMetric>("deposits");
  const [trendIndexed, setTrendIndexed] = useState(false);
  const [snapshotMetric, setSnapshotMetric] = useState<string>("deposits");

  const overviewQuery = useBankingOverview({
    industry_id: "banking",
    period_id: periodId,
    scope_group: scopeGroup,
  });
  const healthQuery = useHealth();
  const datasetMetaQuery = useDatasetMeta();
  const periodsQuery = usePeriods(industryId);
  const metricsQuery = useMetrics(industryId);
  const showQuarterlyRoa = Boolean(metricsQuery.data?.items.some(
    (metric) => metric.metric_id === "quarterly_roa" && metric.observed_scope_groups?.includes(scopeGroup),
  ));
  const trendOptions = showQuarterlyRoa
    ? BANKING_TREND_OPTIONS
    : BANKING_TREND_OPTIONS.filter(({ id }) => id !== "quarterly_roa");
  const activeTrendMeta = trendOptions.find(({ id }) => id === trendMetric) ?? BANKING_TREND_OPTIONS[0]!;
  const effectiveTrendMetric = activeTrendMeta.id;
  const [staticFallback, setStaticFallback] = useState<StaticOverviewSnapshot | null>(null);

  useEffect(() => {
    if (!overviewQuery.isError) return;
    let active = true;
    void loadStaticOverviewSnapshot().then((snap) => {
      if (active && snap?.banking_overview) {
        setStaticFallback(snap);
      }
    });
    return () => {
      active = false;
    };
  }, [overviewQuery.isError]);

  const snapshotBenchmarkQuery = useBenchmarks(
    {
      industry_id: "banking",
      metric_id: snapshotMetric,
      period_id: periodId,
      scope_group: scopeGroup,
      higher_is_better: !LOWER_IS_BETTER_SNAPSHOTS.has(snapshotMetric),
      include_sum: false,
      strict: false,
    },
    { enabled: Boolean(periodId) },
  );

  const trendTimeseriesQuery = useTimeseries(
    {
      industry_id: "banking",
      metric_id: effectiveTrendMetric,
      scope_group: scopeGroup,
    },
    { enabled: trendIndexed || effectiveTrendMetric === "quarterly_roa" },
  );

  const fallbackOverview =
    !overviewQuery.data && overviewQuery.isError
      ? (staticFallback?.banking_overview as BankingOverviewResponse | null | undefined)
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
      return buildTimeSeriesFromIndexed(trendTimeseriesQuery.data?.indexed_series ?? []);
    }
    if (effectiveTrendMetric === "quarterly_roa") {
      return buildTimeSeriesFromGrowth(trendTimeseriesQuery.data?.growth_series ?? []);
    }
    const hist = overview?.historical_series;
    if (!hist) return [];
    const list = hist[effectiveTrendMetric] ?? [];
    return buildTimeSeriesFromGrowth(list);
  }, [trendIndexed, trendTimeseriesQuery.data, overview, effectiveTrendMetric]);

  const snapshotColumns = useMemo<ColumnDef<PeerRankEntryModel>[]>(
    () => [
      {
        accessorKey: "company_name",
        header: "Bank",
        cell: ({ row }) => (
          <div className="flex items-center gap-2">
            <span aria-label={`Rank ${row.original.rank}`} className="w-3 shrink-0 text-[10px] text-slate-500 tabular-nums">{row.original.rank}</span>
            <span aria-hidden="true" className="size-2 shrink-0 rounded-full" style={{ backgroundColor: getCompanyColor(row.original.company_id) }} />
            <div className="leading-tight">
              <Link href={buildHref("/companies", { company: row.original.company_id, reporting_scope: row.original.reporting_scope })} className="text-xs font-semibold text-[#172840] hover:text-cobalt hover:underline">
                {row.original.company_name}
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
          <span className="font-mono text-xs font-semibold text-[#0F172A] tabular-nums">
            {formatMetricValue(row.original.value, row.original.unit)}
          </span>
        ),
      },
      {
        accessorKey: "delta_vs_peer_mean",
        header: "vs. peers",
        meta: { align: "right" },
        cell: ({ row }) => {
          const val = row.original.delta_vs_peer_mean;
          const isRate = row.original.unit === "PERCENT";
          const formatted = isRate
            ? formatPpChange(val)
            : val === null || val === undefined
              ? "—"
              : `${val > 0 ? "+" : ""}${formatInrCrore(val)}`;
          return (
            <span
              className={cn(
                "font-mono text-xs tabular-nums",
                val !== null && val !== undefined && val > 0
                  ? "text-emerald-700"
                  : val !== null && val !== undefined && val < 0
                    ? "text-rose-700"
                    : "text-slate-600",
              )}
            >
              {formatted}
            </span>
          );
        },
      },
      {
        id: "inspect",
        header: "",
        cell: ({ row }) => (
          <InspectPeerButton
            name={row.original.company_name}
            onClick={() =>
              openEvidence({
                kind: "slice",
                title: `${row.original.company_name} · ${row.original.metric_id} (${row.original.period})`,
                companyId: row.original.company_id,
                metricId: row.original.metric_id,
                periodId: row.original.period,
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

  const sectorContextColumns = useMemo<ColumnDef<BankingSectorContextItemModel>[]>(
    () => [
      {
        accessorKey: "period_id",
        header: "Quarter",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-medium text-[#0F172A]">
            {formatPeriodShort(row.original.period_id)}
          </span>
        ),
      },
      {
        accessorKey: "rbi_wss_as_on",
        header: "RBI WSS Date",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#475569]">
            {row.original.rbi_wss_as_on ?? "—"}
          </span>
        ),
      },
      {
        accessorKey: "covered_3bank_deposits_cr",
        header: "3-Bank Deposits",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatInrCrore(row.original.covered_3bank_deposits_cr)}
          </span>
        ),
      },
      {
        accessorKey: "scb_aggregate_deposits_cr",
        header: "All-India SCB Deposits",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatInrCrore(row.original.scb_aggregate_deposits_cr)}
          </span>
        ),
      },
      {
        accessorKey: "covered_share_of_scb_deposits_pct",
        header: "3-Bank Share",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#1D4ED8] tabular-nums">
            {formatPercent(row.original.covered_share_of_scb_deposits_pct, 2)}
          </span>
        ),
      },
      {
        accessorKey: "covered_3bank_cd_ratio_pct",
        header: "3-Bank vs SCB CD%",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatPercent(row.original.covered_3bank_cd_ratio_pct, 1)} vs{" "}
            {formatPercent(row.original.scb_cd_ratio_pct, 1)}
          </span>
        ),
      },
    ],
    [],
  );

  if (overviewQuery.isLoading) {
    return (
      <div className="space-y-4">
        <LoadingBlock
          title="Loading Banking Overview workspace (free-tier public backends may take 30–60s to wake on cold start)…"
          rows={4}
        />
        <LoadingBlock rows={5} />
      </div>
    );
  }

  if (!overview) {
    if (overviewQuery.error) {
      return (
        <StateBanner
          variant="error"
          title="Unable to load banking market overview"
          code={overviewQuery.error.code}
          message={overviewQuery.error.message}
          actionLabel="Retry"
          onAction={() => void overviewQuery.refetch()}
        />
      );
    }
    return (
      <StateBanner
        variant="empty"
        title="No banking overview available"
        message={`No banking overview returned for period '${periodId}' and scope '${scopeGroup}'.`}
      />
    );
  }

  const kpis = overview.headline_kpis;
  const latestSector = overview.latest_sector_context;
  const gnpaLeader = kpis.gnpa_ratio_rankings?.[0];
  const depositsLeader = kpis.deposits_rankings?.[0];
  const nimWeighted = kpis.nim_weighted;
  const coverageCounts = overview.coverage_summary?.counts_by_status ?? {};

  return (
    <div className="space-y-5">
      <OverviewHeader
        title="Indian Banking Market Overview"
        summary="Quarterly balance sheets and earnings for HDFC Bank, ICICI Bank and Axis Bank. Totals cover the selected peers."
        period={formatPeriodShort(overview.period_id, isStaticFallbackActive ? null : selectedPeriodProfile?.fiscal_period_code)}
        scope={getScopeGroupLabel(overview.scope_group)}
        analystHref={buildHref("/analyst")}
        actions={
          <MethodologyPopover
            title="Banking coverage"
            triggerLabel="Coverage"
            methodology={`${kpis.covered_market_label}. Deposits and net advances use period-end Schedule 9 values. Profitability, asset quality, capital and CASA ratios use bank-reported figures from NSE XBRL filings and investor releases. Sector totals come from the RBI Weekly Statistical Supplement.`}
            scopeLabel={getScopeGroupLabel(overview.scope_group)}
            limitations={[
              ...(overview.limitations ?? []),
              ...(kpis.hdfc_quarantined_roa_note ? [kpis.hdfc_quarantined_roa_note] : []),
              "ICICI Bank reports quarterly average CASA balances. HDFC Bank and Axis Bank report period-end balances.",
            ]}
            sourcesCount={overview.sources?.length}
            onInspectSources={() => openEvidence({
              kind: "sources",
              title: "Banking overview sources",
              sources: overview.sources ?? [],
              diagnostics: overview.diagnostics,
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
        <OverviewNotice>The selected scope has limited coverage and may not support comparisons across banks.</OverviewNotice>
      )}

      <OverviewSections sectorLabel="RBI sector context" />

      <section
        id="financials"
        aria-label="Banking Headline KPI Summary Cards"
        className="grid scroll-mt-24 grid-cols-2 gap-px overflow-hidden rounded-lg border border-[#dce3ed] bg-[#dce3ed] md:grid-cols-3 xl:grid-cols-6"
      >
        <KpiCard
          overview
          label="Deposits"
          value={formatInrCrore(kpis.deposits_aggregate.aggregate_sum)}
          delta={
            depositsLeader
              ? `Largest · ${getCompanyShortName(depositsLeader.company_id)}`
              : undefined
          }
          subtext={`${kpis.deposits_aggregate.company_count} covered banks`}
          badge="Peer Sum"
          scopeLabel={getScopeGroupShortLabel(overview.scope_group)}
          formula={kpis.deposits_aggregate.formula}
          sourcesCount={kpis.deposits_aggregate.sources?.length}
          limitations={overview.limitations}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `3-Bank Covered Deposits (${overview.period_id})`,
              formula: kpis.deposits_aggregate.formula,
              sources: kpis.deposits_aggregate.sources ?? [],
              limitations: overview.limitations,
            })
          }
        />

        <KpiCard
          overview
          label="Net advances"
          value={formatInrCrore(kpis.advances_aggregate.aggregate_sum)}
          delta={
            latestSector?.covered_3bank_cd_ratio_pct !== null &&
            latestSector?.covered_3bank_cd_ratio_pct !== undefined
              ? `CD Ratio: ${formatPercent(latestSector.covered_3bank_cd_ratio_pct, 1)}`
              : undefined
          }
          subtext="Period-end · Schedule 9"
          badge="Schedule 9"
          scopeLabel={getScopeGroupShortLabel(overview.scope_group)}
          formula={kpis.advances_aggregate.formula}
          sourcesCount={kpis.advances_aggregate.sources?.length}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `3-Bank Period-End Net Advances (${overview.period_id})`,
              formula: kpis.advances_aggregate.formula,
              sources: kpis.advances_aggregate.sources ?? [],
            })
          }
        />

        <KpiCard
          overview
          label="Net interest income"
          value={formatInrCrore(kpis.nii_aggregate.aggregate_sum)}
          delta={
            nimWeighted.unweighted_mean !== null &&
            nimWeighted.unweighted_mean !== undefined
              ? `Mean NIM: ${formatPercent(nimWeighted.unweighted_mean, 2)}`
              : undefined
          }
          subtext="Quarterly earnings"
          badge="Quarterly Flow"
          scopeLabel={getScopeGroupShortLabel(overview.scope_group)}
          formula={kpis.nii_aggregate.formula}
          sourcesCount={kpis.nii_aggregate.sources?.length}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `3-Bank Net Interest Income (${overview.period_id})`,
              formula: kpis.nii_aggregate.formula,
              sources: kpis.nii_aggregate.sources ?? [],
            })
          }
        />

        <KpiCard
          overview
          label="Profit after tax"
          value={formatInrCrore(kpis.pat_aggregate.aggregate_sum)}
          subtext={`${kpis.pat_aggregate.company_count} banks (${getScopeGroupShortLabel(overview.scope_group)})`}
          badge="3M PAT"
          scopeLabel={getScopeGroupShortLabel(overview.scope_group)}
          formula={kpis.pat_aggregate.formula}
          sourcesCount={kpis.pat_aggregate.sources?.length}
          onInspectEvidence={() =>
            openEvidence({
              kind: "sources",
              title: `3-Bank Profit After Tax (${overview.period_id})`,
              formula: kpis.pat_aggregate.formula,
              sources: kpis.pat_aggregate.sources ?? [],
            })
          }
        />

        <KpiCard
          overview
          label="Share of SCB deposits"
          value={formatPercent(latestSector?.covered_share_of_scb_deposits_pct, 2)}
          delta={
            latestSector?.scb_aggregate_deposits_cr !== null &&
            latestSector?.scb_aggregate_deposits_cr !== undefined
              ? `SCB Total: ${formatInrCrore(latestSector.scb_aggregate_deposits_cr)}`
              : undefined
          }
          subtext={`RBI WSS ${latestSector?.rbi_wss_as_on ?? "—"}`}
          badge="RBI WSS Table 4"
          badgeVariant="warning"
          limitations={[
            "Covered private banks must NEVER be presented as all-India banking totals.",
          ]}
        />

        <KpiCard
          overview
          label="Lowest gross NPA"
          value={gnpaLeader ? formatPercent(gnpaLeader.value, 2) : "—"}
          delta={
            gnpaLeader
              ? `${getCompanyShortName(gnpaLeader.company_id)} · lowest ratio`
              : undefined
          }
          deltaTone="positive"
          subtext="Gross non-performing assets"
          badge="Inverse Rank"
          sourcesCount={gnpaLeader?.sources?.length}
          onInspectEvidence={
            gnpaLeader
              ? () =>
                  openEvidence({
                    kind: "slice",
                    title: `${getCompanyName(gnpaLeader.company_id)} · Gross NPA Ratio (${gnpaLeader.period})`,
                    companyId: gnpaLeader.company_id,
                    periodId: gnpaLeader.period,
                    metricId: "gross_npa_ratio",
                    reportingScope: gnpaLeader.reporting_scope,
                    scopeGroup: gnpaLeader.scope_group,
                  })
              : undefined
          }
        />
      </section>

      {/* Multi-Quarter Banking Trajectory + RBI SCB Macro Context */}
      <section aria-label="Trends and peer rankings" className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="min-w-0 xl:col-span-7">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 px-4 py-3.5 sm:px-5">
            <div>
              <CardTitle className="text-[15px]">Quarterly performance</CardTitle>
              <CardDescription>
                {effectiveTrendMetric === "quarterly_roa"
                  ? "HDFC’s standalone quarterly return on average assets, as filed with NSE."
                  : "Reported results by bank"}
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <MetricSelect label="Trend metric" value={effectiveTrendMetric} options={trendOptions} onChange={setTrendMetric} />
              <IndexToggle indexed={trendIndexed} onChange={setTrendIndexed} />
            </div>
          </CardHeader>
          <CardContent>
            {trendTimeseriesQuery.isLoading ? (
              <LoadingBlock rows={4} />
            ) : trendSeries.length === 0 ? (
              <StateBanner
                variant="insufficient_data"
                title={`No ${activeTrendMeta.label} points in '${scopeGroup}'`}
                message="Try switching back to Banking Standalone for full peer trajectories."
              />
            ) : (
              <TimeSeriesChart
                calendar={periodsQuery.data?.items ?? staticFallback?.periods?.banking?.items ?? []}
                series={trendSeries}
                unit={trendIndexed ? "INDEX_100" : activeTrendMeta.unit}
                isIndexed={trendIndexed}
                height={300}
                ariaLabel={`${activeTrendMeta.label} by quarter`}
                onPointClick={(pt) => {
                  if (pt.companyId) {
                    openEvidence({
                      kind: "slice",
                      title: `${getCompanyName(pt.companyId)} · ${activeTrendMeta.label} (${pt.period})`,
                      companyId: pt.companyId,
                      periodId: pt.period,
                      metricId: effectiveTrendMetric,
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
            <MetricSelect label="Peer ranking metric" value={snapshotMetric} options={BANKING_SNAPSHOT_OPTIONS} onChange={setSnapshotMetric} />
          </CardHeader>
          <CardContent className="flex-1 p-0">
          {snapshotBenchmarkQuery.isLoading ? (
            <div className="p-4">
              <LoadingBlock rows={3} />
            </div>
          ) : (
            <DataTable
              data={
                snapshotBenchmarkQuery.data?.rankings ??
                (() => {
                  const map: Record<string, PeerRankEntryModel[] | undefined> = {
                    deposits: kpis.deposits_rankings,
                    advances: kpis.advances_rankings,
                    net_interest_income: kpis.nii_rankings,
                    net_interest_margin: kpis.nim_rankings,
                    profit_after_tax: kpis.pat_rankings,
                    gross_npa_ratio: kpis.gnpa_ratio_rankings,
                    net_npa_ratio: kpis.nnpa_ratio_rankings,
                    casa_ratio: kpis.casa_ratio_rankings,
                    credit_to_deposit_ratio: kpis.cd_ratio_rankings,
                    crar: kpis.crar_rankings,
                    roa: kpis.roa_rankings,
                  };
                  return map[snapshotMetric] ?? [];
                })()
              }
              columns={snapshotColumns}
              className="rounded-none border-0"
              emptyMessage="No comparable banks for this metric and quarter."
            />
          )}
          </CardContent>
          <div className="mt-3 flex items-center justify-between gap-3 border-t border-[#e2e8f0] px-4 py-3 sm:px-5">
            <span className="text-[11px] text-slate-600">
              {LOWER_IS_BETTER_SNAPSHOTS.has(snapshotMetric) ? "Rank 1 is the lowest ratio" : "Rank 1 is the highest value"}
            </span>
            <ComparePeersLink href={buildHref("/benchmarking", { metric: snapshotMetric })} />
          </div>
        </Card>
      </section>

      <Card id="market-context" className="scroll-mt-24">
        <CardHeader>
          <CardTitle>Banking sector context</CardTitle>
          <CardDescription>Covered bank deposits and lending against RBI totals for scheduled commercial banks</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <DataTable
            data={overview.sector_context ?? []}
            columns={sectorContextColumns}
            className="rounded-none border-0"
            emptyMessage="RBI sector totals are unavailable for this scope."
          />
        </CardContent>
      </Card>

      {kpis.hdfc_quarantined_roa_note && (
        <details className="rounded-lg border border-[#e2e8f0] bg-white px-4 py-3 text-xs text-slate-700">
          <summary className="cursor-pointer font-semibold">ROA and CASA reporting notes</summary>
          <p className="mt-2 leading-relaxed">{kpis.hdfc_quarantined_roa_note} ICICI reports quarterly average balance for CASA. HDFC and Axis report period-end balance.</p>
        </details>
      )}

      {/* Top Deterministic Banking Insights */}
      <Card id="research-highlights" className="scroll-mt-24">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>Research highlights</CardTitle>
            <CardDescription>Notable changes with links to the underlying filings</CardDescription>
          </div>
          <CardAction>
            <Button asChild variant="outline" size="xs">
              <Link href={buildHref("/intelligence")}>
                <span>All {overview.total_insights_count} Banking Insights</span>
                <ArrowUpRight className="size-3" />
              </Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          {(overview.top_insights?.length ?? 0) === 0 ? (
            <StateBanner
              variant="empty"
              title="No deterministic banking insights matched selected filters"
              message={`No deterministic insights matched period '${periodId}' inside '${scopeGroup}'.`}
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

      {/* Coverage & Diagnostics */}
      <div id="data-coverage" className="scroll-mt-24 rounded-lg border border-[#E2E8F0] bg-white px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-[#0F172A]">
              Banking Audit Coverage:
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
              <span>Inspect Banking Integrity Matrix</span>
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
