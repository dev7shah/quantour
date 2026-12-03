"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertCircle,
  ArrowUpRight,
  Building2,
  FileSearch,
  Landmark,
  ShieldAlert,
} from "lucide-react";
import {
  buildTimeSeriesFromGrowth,
  buildTimeSeriesFromIndexed,
  TimeSeriesChart,
} from "@/components/charts/TimeSeriesChart";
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
  useBankingOverview,
  useBenchmarks,
  useCompanies,
  useDatasetMeta,
  useHealth,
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
  | "crar";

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
  const companiesQuery = useCompanies(industryId);
  const periodsQuery = usePeriods(industryId);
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

  const indexedTimeseriesQuery = useTimeseries(
    {
      industry_id: "banking",
      metric_id: trendMetric,
      scope_group: scopeGroup,
    },
    { enabled: trendIndexed },
  );

  const fallbackOverview =
    !overviewQuery.data && overviewQuery.isError
      ? (staticFallback?.banking_overview as BankingOverviewResponse | null | undefined)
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
      return buildTimeSeriesFromIndexed(indexedTimeseriesQuery.data?.indexed_series ?? []);
    }
    const hist = overview?.historical_series;
    if (!hist) return [];
    const list = hist[trendMetric] ?? [];
    return buildTimeSeriesFromGrowth(list);
  }, [trendIndexed, indexedTimeseriesQuery.data, overview, trendMetric]);

  const activeTrendMeta =
    BANKING_TREND_OPTIONS.find((m) => m.id === trendMetric) ?? BANKING_TREND_OPTIONS[0]!;

  const snapshotColumns = useMemo<ColumnDef<PeerRankEntryModel>[]>(
    () => [
      {
        accessorKey: "rank",
        header: "Rank",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#0F172A]">
            #{row.original.rank}
          </span>
        ),
      },
      {
        accessorKey: "company_name",
        header: "Bank",
        cell: ({ row }) => (
          <div className="flex items-center gap-2">
            <span
              className="h-2.5 w-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: getCompanyColor(row.original.company_id) }}
            />
            <Link
              href={buildHref("/companies", {
                company: row.original.company_id,
                reporting_scope: row.original.reporting_scope,
              })}
              className="font-medium text-[#0F172A] hover:text-[#1D4ED8] hover:underline"
            >
              {row.original.company_name}
            </Link>
          </div>
        ),
      },
      {
        accessorKey: "value",
        header: "Value",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#0F172A] tabular-nums">
            {formatMetricValue(row.original.value, row.original.unit)}
          </span>
        ),
      },
      {
        accessorKey: "delta_vs_peer_mean",
        header: "Vs. Peer Mean",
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
        accessorKey: "reporting_scope",
        header: "Perimeter",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-[10px]">
            {row.original.reporting_scope}
          </Badge>
        ),
      },
      {
        id: "inspect",
        header: "",
        cell: ({ row }) => (
          <Button
            variant="ghost"
            size="xs"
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
          >
            <FileSearch className="size-3.5 text-[#1D4ED8]" />
          </Button>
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

      {/* Header & Covered Private-Sector Boundary Disclosure */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Landmark className="size-4 text-[#0F4C81]" />
            <h1 className="text-base font-semibold tracking-tight text-[#0F172A] sm:text-lg">
              Indian Banking Market Overview
            </h1>
            <Badge variant="primary" className="font-mono text-[11px]">
              {formatPeriodShort(overview.period_id, selectedPeriodProfile?.fiscal_period_code)}{" "}
              · {overview.period_id}
            </Badge>
            <Badge
              variant={isIsolatedScope ? "warning" : "secondary"}
              className="text-[11px]"
            >
              {getScopeGroupShortLabel(overview.scope_group)}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#475569]">
            Covered private-sector banking benchmark across{" "}
            {((companiesQuery.data?.items ?? []).length > 0
              ? (companiesQuery.data?.items ?? [])
                  .filter((c) => c.company_id !== "industry_regulator")
                  .map((c) => getCompanyShortName(c.company_id, c.company_name))
                  .join(", ")
              : "HDFC Bank, ICICI Bank, Axis Bank")}{" "}
            backed by SEBI Reg 33 NSE XBRL filings, bank IR releases, and RBI WSS macro tables.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant="warning"
            className="gap-1.5 px-2.5 py-1 text-[11px]"
            title={kpis.covered_market_label}
          >
            <Building2 className="size-3" />
            <span>
              3-Bank Share: {formatPercent(latestSector?.covered_share_of_scb_deposits_pct, 2)} of SCB Deposits · Not All-India Total
            </span>
          </Badge>
          <MethodologyPopover
            title="Banking Coverage & Scope Architecture"
            methodology={`${kpis.covered_market_label}. Deposits & Net Advances use Balance Sheet Schedule 9 period-end values; NIM, GNPA%, NNPA%, Specific PCR, CRAR, CET1, and CASA use bank-reported ratios.`}
            scopeLabel={getScopeGroupLabel(overview.scope_group)}
            limitations={overview.limitations}
            sourcesCount={overview.sources?.length}
            onInspectSources={() =>
              openEvidence({
                kind: "sources",
                title: `Banking Overview Sources (${overview.period_id})`,
                subtitle: getScopeGroupLabel(overview.scope_group),
                sources: overview.sources ?? [],
                diagnostics: overview.diagnostics,
                limitations: overview.limitations,
              })
            }
          />
        </div>
      </div>

      {/* Explicit HDFC ROA & CASA Methodology Callouts */}
      {kpis.hdfc_quarantined_roa_note ? (
        <StateBanner
          variant="warning"
          title="Strict Accounting Hygiene: Standalone ROA & CASA Denominator Caveats"
          message={`${kpis.hdfc_quarantined_roa_note} In addition, ICICI Bank discloses Quarterly Average Balance (QAB) CASA while HDFC Bank and Axis Bank disclose Period-End (MEB) CASA.`}
        />
      ) : null}

      {/* 6 Headline Banking KPI Cards */}
      <section
        aria-label="Banking Headline KPI Summary Cards"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6"
      >
        <KpiCard
          label="3-Bank Covered Deposits"
          value={formatInrCrore(kpis.deposits_aggregate.aggregate_sum)}
          delta={
            depositsLeader
              ? `Leader: ${getCompanyShortName(depositsLeader.company_id)} (${formatInrCrore(depositsLeader.value)})`
              : undefined
          }
          subtext={`${kpis.deposits_aggregate.company_count} banks · is_full_market_total=False`}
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
          label="3-Bank Net Advances (Sch. 9)"
          value={formatInrCrore(kpis.advances_aggregate.aggregate_sum)}
          delta={
            latestSector?.covered_3bank_cd_ratio_pct !== null &&
            latestSector?.covered_3bank_cd_ratio_pct !== undefined
              ? `CD Ratio: ${formatPercent(latestSector.covered_3bank_cd_ratio_pct, 1)}`
              : undefined
          }
          subtext="Period-End Net Advances (excl. gross advances)"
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
          label="3-Bank Net Interest Income"
          value={formatInrCrore(kpis.nii_aggregate.aggregate_sum)}
          delta={
            nimWeighted.unweighted_mean !== null &&
            nimWeighted.unweighted_mean !== undefined
              ? `Mean NIM: ${formatPercent(nimWeighted.unweighted_mean, 2)}`
              : undefined
          }
          subtext="3-Month standalone quarterly NII"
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
          label="3-Bank Profit After Tax"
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
          label="Share of Indian SCB Deposits"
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
          label="Asset Quality Leader (GNPA)"
          value={gnpaLeader ? formatPercent(gnpaLeader.value, 2) : "—"}
          delta={
            gnpaLeader
              ? `Rank #1: ${getCompanyShortName(gnpaLeader.company_id)} (Lowest GNPA%)`
              : undefined
          }
          deltaTone="positive"
          subtext="Higher asset quality = lower Gross NPA %"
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
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-7">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>
                Multi-Quarter Banking Trajectory · {activeTrendMeta.label}
              </CardTitle>
              <CardDescription>
                Click any quarter marker to audit the verified filing &amp; XBRL/IR provenance
              </CardDescription>
            </div>
            <CardAction className="flex flex-wrap items-center gap-1.5">
              <div className="flex flex-wrap rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-0.5">
                {BANKING_TREND_OPTIONS.slice(0, 6).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setTrendMetric(opt.id)}
                    className={cn(
                      "rounded px-2 py-1 text-[11px] font-medium transition-colors",
                      trendMetric === opt.id
                        ? "bg-white text-[#0F172A] shadow-xs"
                        : "text-[#475569] hover:text-[#0F172A]",
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <Button
                type="button"
                variant={trendIndexed ? "secondary" : "outline"}
                size="xs"
                onClick={() => setTrendIndexed((v) => !v)}
              >
                {trendIndexed ? "Indexed (100)" : "Raw Units"}
              </Button>
            </CardAction>
          </CardHeader>
          <CardContent>
            {trendIndexed && indexedTimeseriesQuery.isLoading ? (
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
                height={275}
                onPointClick={(pt) => {
                  if (pt.companyId) {
                    openEvidence({
                      kind: "slice",
                      title: `${getCompanyName(pt.companyId)} · ${activeTrendMeta.label} (${pt.period})`,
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

        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle>RBI SCB System vs. Covered 3-Bank Share</CardTitle>
            <CardDescription>
              Direct Excel ingestion of RBI Weekly Statistical Supplement Table 4 prevents equating covered banks with all-India totals
            </CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            <DataTable
              data={overview.sector_context ?? []}
              columns={sectorContextColumns}
              className="rounded-none border-0"
              emptyMessage="RBI SCB macro context unavailable for selected scope."
            />
          </CardContent>
        </Card>
      </div>

      {/* Cross-Metric Bank Scorecard Table */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Peer Bank Scorecard · {formatPeriodShort(overview.period_id)}
            </CardTitle>
            <CardDescription>
              Scope-isolated ranking within <code className="font-mono">{overview.scope_group}</code>{" "}
              (
              {LOWER_IS_BETTER_SNAPSHOTS.has(snapshotMetric)
                ? "Rank #1 = lowest ratio"
                : "Rank #1 = highest value"}
              )
            </CardDescription>
          </div>
          <CardAction className="flex flex-wrap gap-1">
            {BANKING_SNAPSHOT_OPTIONS.map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => setSnapshotMetric(m.id)}
                className={cn(
                  "rounded border px-2 py-1 text-[11px] font-medium transition-colors",
                  snapshotMetric === m.id
                    ? "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                    : "border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]",
                )}
              >
                {m.label}
              </button>
            ))}
          </CardAction>
        </CardHeader>
        <CardContent className="p-0">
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
              emptyMessage={`No valid observations in '${scopeGroup}' for ${snapshotMetric} at ${overview.period_id}.`}
            />
          )}
        </CardContent>
      </Card>

      {/* Top Deterministic Banking Insights */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>Deterministic Banking Intelligence</CardTitle>
            <CardDescription>
              Rule-backed findings on loan vs deposit growth, NII vs NIM spread divergence, GNPA trends, CASA &amp; capital headroom
            </CardDescription>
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
      <div className="rounded-md border border-[#E2E8F0] bg-white px-4 py-3">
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

      {isIsolatedScope ? (
        <div className="flex items-start gap-2 rounded border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950">
          <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-amber-700" />
          <span>
            Active scope <code className="font-mono">{scopeGroup}</code> is isolated from cross-bank peer comparability.
          </span>
        </div>
      ) : null}

      <DiagnosticsPanel
        diagnostics={overview.diagnostics}
        limitations={overview.limitations}
      />
    </div>
  );
}
