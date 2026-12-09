"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertTriangle,
  ArrowUpRight,
  Building2,
  FileSearch,
  Lock,
  ShieldAlert,
  Unlock,
} from "lucide-react";
import { BankingCompanyPillars } from "@/components/banking/BankingCompanyPillars";
import { IndAsWedgeChart } from "@/components/charts/IndAsWedgeChart";
import {
  buildMovingAverageOverlay,
  buildTimeSeriesFromGrowth,
  buildTimeSeriesFromIndexed,
  TimeSeriesChart,
  type TimeSeriesLineInput,
} from "@/components/charts/TimeSeriesChart";
import { WaterfallDecompositionChart } from "@/components/charts/WaterfallDecompositionChart";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { KpiCard } from "@/components/common/KpiCard";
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
import {
  useCapexIntensity,
  useCompanies,
  useDecomposition,
  useIndAs116Reconciliation,
  useInsights,
  usePeriods,
  useScopes,
  useSources,
  useTimeseries,
} from "@/lib/api/queries";
import type {
  DiagnosticMessageModel,
  SourceProvenanceModel,
  TimeseriesResponse,
} from "@/lib/api/types";
import {
  COMPANY_SHORT_NAMES,
  getCompanyColor,
  getCompanyName,
  getCompanyShortName,
  getDefaultScopeForIndustry,
  getScopeGroupLabel,
  SCOPE_GROUP_METADATA,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import {
  formatChecksum,
  formatDate,
  formatMetricValue,
  formatNumber,
  formatPctChange,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { cn } from "@/lib/utils";

type CoreMetricMeta = {
  id: string;
  label: string;
  unit: string;
};

const TELECOM_CORE_METRICS: CoreMetricMeta[] = [
  { id: "revenue", label: "Operating Revenue", unit: "INR_CRORE" },
  { id: "ebitda", label: "EBITDA", unit: "INR_CRORE" },
  { id: "ebitda_margin", label: "EBITDA Margin", unit: "PERCENT" },
  { id: "arpu", label: "Mobile ARPU", unit: "INR_PER_USER_MONTH" },
  { id: "subscribers", label: "Subscribers", unit: "MILLION_SUBSCRIBERS" },
  { id: "capex", label: "CAPEX", unit: "INR_CRORE" },
];

const BANKING_CORE_METRICS: CoreMetricMeta[] = [
  { id: "deposits", label: "Total Deposits", unit: "INR_CRORE" },
  { id: "advances", label: "Net Advances (Sch. 9)", unit: "INR_CRORE" },
  { id: "net_interest_income", label: "Net Interest Income", unit: "INR_CRORE" },
  { id: "net_interest_margin", label: "Net Interest Margin", unit: "PERCENT" },
  { id: "gross_npa_ratio", label: "Gross NPA Ratio", unit: "PERCENT" },
  { id: "casa_ratio", label: "CASA Ratio", unit: "PERCENT" },
];

const SCOPE_TO_GROUP_FALLBACK: Record<string, string> = {
  india_mobile: "india_operator_reported",
  rjil_standalone: "india_operator_reported",
  consolidated_india: "india_operator_reported",
  digital_services_jpl: "jpl_digital_consolidated",
  consolidated_group: "airtel_consolidated_group",
  cash_ebitda_pre_indas116: "pre_indas116_cash",
  trai_wireless_total: "trai_regulatory_wireless",
  trai_mobile_only: "trai_regulatory_mobile",
  trai_rural_wireless: "trai_regulatory_rural_wireless",
  hdfc_standalone: "banking_standalone",
  icici_standalone: "banking_standalone",
  axis_standalone: "banking_standalone",
  hdfc_consolidated: "banking_consolidated",
  icici_consolidated: "banking_consolidated",
  axis_consolidated: "banking_consolidated",
  hdfc_non_annualised_roa: "hdfc_non_annualised_roa",
  rbi_macro_system: "rbi_macro_system",
};

interface HistoricalTableRow {
  period: string;
  periodSeq: number;
  value: number | null;
  unit: string;
  qoqPct: number | null;
  qoqPp: number | null;
  yoyPct: number | null;
  yoyPp: number | null;
  movingAverage: number | null;
  indexedValue: number | null;
  reportingScope: string;
  scopeGroup: string;
}

export default function CompaniesPage() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { industryId, periodId, buildHref } = useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();

  const companiesQuery = useCompanies(industryId);
  const scopesQuery = useScopes(industryId);
  const periodsQuery = usePeriods(industryId);

  const companies = useMemo(
    () =>
      (companiesQuery.data?.items ?? []).filter(
        (c) => c.company_id !== "industry_regulator",
      ),
    [companiesQuery.data],
  );
  const periods = useMemo(
    () =>
      [...(periodsQuery.data?.items ?? [])].sort(
        (a, b) => a.period_seq - b.period_seq,
      ),
    [periodsQuery.data],
  );

  // URL param sync for ?company=...&reporting_scope=...
  const urlCompany = searchParams.get("company");
  const urlScope = searchParams.get("reporting_scope");
  const urlMetric = searchParams.get("metric");

  const defaultCompanyForIndustry = industryId === "banking" ? "hdfc" : "airtel";
  const selectedCompany = useMemo(() => {
    if (companies.length === 0) return null;
    return (
      companies.find((c) => c.company_id === urlCompany) ??
      companies.find((c) => c.company_id === defaultCompanyForIndustry) ??
      companies[0] ??
      null
    );
  }, [companies, urlCompany, defaultCompanyForIndustry]);

  const companyId =
    selectedCompany?.company_id ?? urlCompany ?? defaultCompanyForIndustry;

  const observedScopes = useMemo(() => {
    const scopes = selectedCompany?.observed_reporting_scopes ?? [];
    if (scopes.length > 0) return scopes;
    if (selectedCompany?.default_reporting_scope) {
      return [selectedCompany.default_reporting_scope];
    }
    return [industryId === "banking" ? "hdfc_standalone" : "india_mobile"];
  }, [selectedCompany, industryId]);

  const activeReportingScope = useMemo(() => {
    if (urlScope && observedScopes.includes(urlScope)) {
      return urlScope;
    }
    return (
      selectedCompany?.default_reporting_scope ??
      observedScopes[0] ??
      (industryId === "banking" ? "hdfc_standalone" : "india_mobile")
    );
  }, [urlScope, observedScopes, selectedCompany, industryId]);

  const activeScopeGroup = useMemo(() => {
    const match = scopesQuery.data?.comparable_series.find(
      (s) =>
        s.company_id === companyId && s.reporting_scope === activeReportingScope,
    );
    if (match?.scope_group) return match.scope_group;
    return (
      SCOPE_TO_GROUP_FALLBACK[activeReportingScope] ??
      getDefaultScopeForIndustry(industryId)
    );
  }, [scopesQuery.data, companyId, activeReportingScope, industryId]);

  const updateUrlSelection = useCallback(
    (nextCompanyId: string, nextScope?: string) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set("company", nextCompanyId);
      if (nextScope) {
        params.set("reporting_scope", nextScope);
      } else {
        params.delete("reporting_scope");
      }
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  const handleCompanyChange = (nextId: string) => {
    const target = companies.find((c) => c.company_id === nextId);
    updateUrlSelection(nextId, target?.default_reporting_scope);
  };

  const handleScopeChange = (nextScope: string) => {
    updateUrlSelection(companyId, nextScope);
  };

  const coreMetrics = useMemo(
    () => (industryId === "banking" ? BANKING_CORE_METRICS : TELECOM_CORE_METRICS),
    [industryId],
  );
  const chartMetrics = useMemo(() => {
    const observed = (scopesQuery.data?.comparable_series ?? []).filter(
      (series) => series.company_id === companyId && series.reporting_scope === activeReportingScope,
    );
    if (observed.length === 0) return coreMetrics;
    const coreIds = new Set(coreMetrics.map(({ id }) => id));
    return [
      ...coreMetrics.filter(({ id }) => observed.some(({ metric_id }) => metric_id === id)),
      ...observed
        .filter(({ metric_id }) => !coreIds.has(metric_id))
        .map(({ metric_id, metric_name, canonical_unit }) => ({
          id: metric_id, label: metric_name, unit: canonical_unit,
        })),
    ];
  }, [scopesQuery.data, companyId, activeReportingScope, coreMetrics]);
  const [selectedMetricState, setSelectedMetricState] = useState<string>("revenue");
  const activeMetric = useMemo(() => {
    if (chartMetrics.some((m) => m.id === selectedMetricState)) {
      return selectedMetricState;
    }
    return chartMetrics[0]!.id;
  }, [chartMetrics, selectedMetricState]);
  const setActiveMetric = setSelectedMetricState;

  useEffect(() => {
    setSelectedMetricState(urlMetric ?? (industryId === "banking" ? "deposits" : "revenue"));
    setCagrOverride(false);
  }, [industryId, urlMetric]);

  const [trendMode, setTrendMode] = useState<"raw" | "indexed">("raw");
  const [cagrOverride, setCagrOverride] = useState(false);
  const [decompStart, setDecompStart] = useState("2025-Q2");
  const [decompEnd, setDecompEnd] = useState("2026-Q3");

  // Unconditional 6-metric timeseries queries scoped strictly to active company & reporting_scope
  const tsReady = Boolean(selectedCompany && observedScopes.includes(activeReportingScope));
  const ts0 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[0]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[0]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[0]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );
  const ts1 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[1]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[1]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[1]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );
  const ts2 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[2]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[2]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[2]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );
  const ts3 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[3]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[3]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[3]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );
  const ts4 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[4]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[4]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[4]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );
  const ts5 = useTimeseries(
    {
      industry_id: industryId,
      metric_id: coreMetrics[5]!.id,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: activeMetric === coreMetrics[5]!.id && cagrOverride ? 5 : 8,
      min_cagr_years: activeMetric === coreMetrics[5]!.id && cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady },
  );

  const tsByMetric = useMemo<Record<string, TimeseriesResponse | undefined>>(
    () => ({
      [coreMetrics[0]!.id]: ts0.data,
      [coreMetrics[1]!.id]: ts1.data,
      [coreMetrics[2]!.id]: ts2.data,
      [coreMetrics[3]!.id]: ts3.data,
      [coreMetrics[4]!.id]: ts4.data,
      [coreMetrics[5]!.id]: ts5.data,
    }),
    [coreMetrics, ts0.data, ts1.data, ts2.data, ts3.data, ts4.data, ts5.data],
  );

  const isCoreMetric = coreMetrics.some(({ id }) => id === activeMetric);
  const additionalTimeseries = useTimeseries(
    {
      industry_id: industryId,
      metric_id: activeMetric,
      company_ids: [companyId],
      reporting_scope: activeReportingScope,
      min_cagr_periods: cagrOverride ? 5 : 8,
      min_cagr_years: cagrOverride ? 1.0 : 2.0,
    },
    { enabled: tsReady && !isCoreMetric },
  );
  const activeTsResponse = isCoreMetric ? tsByMetric[activeMetric] : additionalTimeseries.data;
  const activeTsLoading =
    (!isCoreMetric && additionalTimeseries.isLoading) ||
    (activeMetric === coreMetrics[0]!.id && ts0.isLoading) ||
    (activeMetric === coreMetrics[1]!.id && ts1.isLoading) ||
    (activeMetric === coreMetrics[2]!.id && ts2.isLoading) ||
    (activeMetric === coreMetrics[3]!.id && ts3.isLoading) ||
    (activeMetric === coreMetrics[4]!.id && ts4.isLoading) ||
    (activeMetric === coreMetrics[5]!.id && ts5.isLoading);

  const isTelecom = industryId === "telecom";

  const capexIntensityQuery = useCapexIntensity(
    {
      industry_id: industryId,
      scope_group: activeScopeGroup,
      company_id: companyId,
    },
    { enabled: isTelecom && tsReady },
  );

  const decompositionQuery = useDecomposition(
    {
      industry_id: industryId,
      company_id: companyId,
      reporting_scope: activeReportingScope,
      start_period_id: decompStart,
      end_period_id: decompEnd,
    },
    { enabled: isTelecom && tsReady },
  );

  const indAsQuery = useIndAs116Reconciliation(
    {
      industry_id: industryId,
      company_id: companyId,
    },
    { enabled: isTelecom && tsReady },
  );

  const insightsQuery = useInsights({
    industry_id: industryId,
    company_id: companyId,
  });

  const sourcesQuery = useSources({
    industry_id: industryId,
    company_id: companyId,
  });

  const activeScopeMeta = SCOPE_GROUP_METADATA[activeScopeGroup];
  const isIsolatedScope = activeScopeMeta
    ? !activeScopeMeta.peerComparable
    : false;

  const activeMetricMeta =
    chartMetrics.find((m) => m.id === activeMetric) ?? chartMetrics[0];

  // Active trajectory chart series + moving average
  const activeTrendSeries = useMemo(() => {
    if (!activeTsResponse) return [];
    return trendMode === "indexed"
      ? buildTimeSeriesFromIndexed(activeTsResponse.indexed_series ?? [])
      : buildTimeSeriesFromGrowth(activeTsResponse.growth_series ?? []);
  }, [activeTsResponse, trendMode]);

  const activeMaOverlay = useMemo(() => {
    if (!activeTsResponse || trendMode !== "raw") return undefined;
    return buildMovingAverageOverlay(
      activeTsResponse.moving_average_series ?? [],
      `${activeTsResponse.ma_window}Q Trailing MA`,
    );
  }, [activeTsResponse, trendMode]);

  // CAPEX Intensity chart series (null-preserving!)
  const capexIntensityChartSeries = useMemo<TimeSeriesLineInput[]>(() => {
    const items = capexIntensityQuery.data?.items ?? [];
    if (items.length === 0) return [];
    const sourceItems = items.filter((i) => i.reporting_scope === activeReportingScope);
    if (sourceItems.length === 0) return [];
    return [
      {
        id: `${companyId}::capex_intensity`,
        label: `${COMPANY_SHORT_NAMES[companyId] ?? companyId} CAPEX Intensity (%)`,
        companyId,
        reportingScope: sourceItems[0]?.reporting_scope ?? activeReportingScope,
        color: getCompanyColor(companyId),
        points: sourceItems.map((item) => ({
          period: item.period,
          value:
            item.status === "ok" && item.value
              ? item.value.capex_intensity_pct
              : null,
          status: item.status,
        })),
      },
    ];
  }, [capexIntensityQuery.data, companyId, activeReportingScope]);

  // Historical DataTable rows merging growth + MA + indexed
  const historicalRows = useMemo<HistoricalTableRow[]>(() => {
    if (!activeTsResponse) return [];
    const maMap = new Map<string, number | null>();
    for (const m of activeTsResponse.moving_average_series ?? []) {
      maMap.set(m.period, m.moving_average ?? null);
    }
    const idxMap = new Map<string, number | null>();
    for (const i of activeTsResponse.indexed_series ?? []) {
      idxMap.set(i.period, i.indexed_value ?? null);
    }
    return [...(activeTsResponse.growth_series ?? [])]
      .sort((a, b) => b.period_seq - a.period_seq)
      .map((g) => ({
        period: g.period,
        periodSeq: g.period_seq,
        value: g.value ?? null,
        unit: g.unit,
        qoqPct: g.qoq_pct ?? null,
        qoqPp: g.qoq_pp_change ?? null,
        yoyPct: g.yoy_pct ?? null,
        yoyPp: g.yoy_pp_change ?? null,
        movingAverage: maMap.get(g.period) ?? null,
        indexedValue: idxMap.get(g.period) ?? null,
        reportingScope: g.reporting_scope,
        scopeGroup: g.scope_group,
      }));
  }, [activeTsResponse]);

  const historicalColumns = useMemo<ColumnDef<HistoricalTableRow>[]>(
    () => [
      {
        accessorKey: "period",
        header: "Period",
        cell: ({ row }) => (
          <div className="flex items-center gap-1.5 font-mono">
            <span className="font-semibold text-[#0F172A]">
              {formatPeriodShort(row.original.period)}
            </span>
            <span className="text-[10px] text-[#475569]">
              ({row.original.period})
            </span>
          </div>
        ),
      },
      {
        accessorKey: "value",
        header: "Reported Value",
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
        cell: ({ row }) => {
          const isPp = row.original.unit === "PERCENT";
          const val = isPp ? row.original.qoqPp : row.original.qoqPct;
          return (
            <span
              className={cn(
                "font-mono",
                val !== null && val > 0
                  ? "text-emerald-700"
                  : val !== null && val < 0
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
        cell: ({ row }) => {
          const isPp = row.original.unit === "PERCENT";
          const val = isPp ? row.original.yoyPp : row.original.yoyPct;
          return (
            <span
              className={cn(
                "font-mono",
                val !== null && val > 0
                  ? "text-emerald-700"
                  : val !== null && val < 0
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
        accessorKey: "movingAverage",
        header: "4Q Trailing MA",
        meta: { align: "right" },
        cell: ({ row }) => (
          <span className="font-mono text-[#475569]">
            {formatMetricValue(row.original.movingAverage, row.original.unit)}
          </span>
        ),
      },
      {
        accessorKey: "indexedValue",
        header: "Base-100",
        meta: { align: "right" },
        cell: ({ row }) => (
          <span className="font-mono text-[#475569]">
            {formatNumber(row.original.indexedValue, 1)}
          </span>
        ),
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
                title: `${getCompanyName(companyId)} · ${activeMetric} (${row.original.period})`,
                companyId,
                periodId: row.original.period,
                metricId: activeMetric,
                reportingScope: row.original.reportingScope,
                scopeGroup: row.original.scopeGroup,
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
    [companyId, activeMetric, openEvidence],
  );

  const sourceColumns = useMemo<ColumnDef<SourceProvenanceModel>[]>(
    () => [
      {
        accessorKey: "period_id",
        header: "Period",
        cell: ({ row }) => (
          <span className="font-mono font-semibold text-[#0F172A]">
            {formatPeriodShort(
              row.original.period_id,
              row.original.fiscal_period_code,
            )}
          </span>
        ),
      },
      {
        accessorKey: "title",
        header: "Filing / Report Title",
        cell: ({ row }) => (
          <div className="max-w-md space-y-0.5">
            <div className="font-medium text-[#0F172A]">
              {row.original.title}
            </div>
            <div className="text-[10px] text-[#475569]">
              {row.original.publisher} · Published{" "}
              {formatDate(row.original.publication_date)}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "source_type",
        header: "Type",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-[10px]">
            {row.original.source_type}
          </Badge>
        ),
      },
      {
        accessorKey: "sha256_checksum",
        header: "SHA-256",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#475569]">
            {formatChecksum(row.original.sha256_checksum)}
          </span>
        ),
      },
      {
        accessorKey: "valid_count",
        header: "Audited Obs.",
        meta: { align: "right" },
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#0F172A]">
            {row.original.valid_count}/{row.original.total_observations}
          </span>
        ),
      },
      {
        id: "inspect",
        header: "Audit",
        enableSorting: false,
        meta: { align: "right" },
        cell: ({ row }) => (
          <Button asChild variant="ghost" size="xs" className="h-6 text-[11px] text-[#1D4ED8]">
            <Link
              href={buildHref("/evidence", {
                company: companyId,
                source: row.original.source_id,
              })}
            >
              <span>Explorer</span>
              <ArrowUpRight className="size-3" />
            </Link>
          </Button>
        ),
      },
    ],
    [buildHref, companyId],
  );

  // Valid end period options strictly after decompStart
  const validDecompEndPeriods = useMemo(() => {
    const startIdx = periods.findIndex((p) => p.period_id === decompStart);
    if (startIdx === -1) return periods;
    return periods.slice(startIdx + 1);
  }, [periods, decompStart]);

  const handleDecompStartChange = (nextStart: string) => {
    setDecompStart(nextStart);
    const startSeq =
      periods.find((p) => p.period_id === nextStart)?.period_seq ?? 0;
    const endSeq =
      periods.find((p) => p.period_id === decompEnd)?.period_seq ?? 0;
    if (endSeq <= startSeq) {
      const nextValid = periods.find((p) => p.period_seq > startSeq);
      if (nextValid) setDecompEnd(nextValid.period_id);
    }
  };

  const cagrResult = activeTsResponse?.cagr_results?.[0];

  const allDiagnostics = useMemo<DiagnosticMessageModel[]>(
    () => [
      ...(activeTsResponse?.diagnostics ?? []),
      ...(capexIntensityQuery.data?.diagnostics ?? []),
      ...(decompositionQuery.data?.diagnostics ?? []),
      ...(indAsQuery.data?.diagnostics ?? []),
    ],
    [
      activeTsResponse,
      capexIntensityQuery.data,
      decompositionQuery.data,
      indAsQuery.data,
    ],
  );

  const allLimitations = useMemo<string[]>(
    () => [
      ...(activeTsResponse?.limitations ?? []),
      ...(capexIntensityQuery.data?.limitations ?? []),
      ...(decompositionQuery.data?.limitations ?? []),
      ...(indAsQuery.data?.limitations ?? []),
    ],
    [
      activeTsResponse,
      capexIntensityQuery.data,
      decompositionQuery.data,
      indAsQuery.data,
    ],
  );

  return (
    <div className="space-y-5">
      {/* Company Selector & Reporting Scope Controls */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Company Intelligence Deep-Dive
            </h1>
            <Badge variant="primary" className="font-mono text-[11px]">
              {formatPeriodShort(periodId)} · {periodId}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#475569]">
            {isTelecom
              ? "Explore company results, growth, capital spending, and the filings behind each figure."
              : "Explore bank earnings, lending, deposits, credit quality, and capital ratios."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Company Pills */}
          <div className="inline-flex rounded-md border border-[#E2E8F0] bg-white p-0.5">
            {companies.map((c) => {
              const active = c.company_id === companyId;
              return (
                <button
                  key={c.company_id}
                  type="button"
                  onClick={() => handleCompanyChange(c.company_id)}
                  className={cn(
                    "inline-flex cursor-pointer items-center gap-1.5 rounded-sm px-3 py-1 text-xs font-medium transition-colors",
                    active
                      ? "bg-[#0F172A] text-white"
                      : "text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: getCompanyColor(c.company_id) }}
                  />
                  <span>
                    {getCompanyShortName(c.company_id, c.company_name)}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Reporting Scope Selector (strictly filtered to observed scopes) */}
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] font-medium text-[#475569]">
              Scope:
            </span>
            <Select
              value={activeReportingScope}
              onValueChange={handleScopeChange}
            >
              <SelectTrigger aria-label="Company reporting scope" size="sm" className="min-w-[185px] font-mono">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {observedScopes.map((s) => (
                  <SelectItem key={s} value={s} className="font-mono text-xs">
                    {s}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
      </div>

      {/* Company Profile Header Card */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <div
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md border border-[#E2E8F0] bg-slate-50"
                style={{
                  borderLeftWidth: 4,
                  borderLeftColor: getCompanyColor(companyId),
                }}
              >
                <Building2 className="size-5 text-[#0F172A]" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold text-[#0F172A]">
                    {selectedCompany?.legal_entity_name ??
                      getCompanyName(companyId)}
                  </h2>
                  {selectedCompany?.ticker ? (
                    <Badge variant="outline" className="font-mono text-[10px]">
                      {selectedCompany.exchange
                        ? `${selectedCompany.exchange}: `
                        : ""}
                      {selectedCompany.ticker}
                    </Badge>
                  ) : null}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-[#475569]">
                  {selectedCompany?.parent_company ? (
                    <span>
                      Parent:{" "}
                      <strong className="font-medium text-[#0F172A]">
                        {selectedCompany.parent_company}
                      </strong>
                    </span>
                  ) : null}
                  <span>
                    FY Alignment: April–March (Start Month{" "}
                    {selectedCompany?.reporting_fiscal_start_month ?? 4})
                  </span>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="primary" className="font-mono text-[10px]">
                reporting_scope: {activeReportingScope}
              </Badge>
              <Badge
                variant={isIsolatedScope ? "warning" : "success"}
                className="text-[10px]"
              >
                {getScopeGroupLabel(activeScopeGroup)}
              </Badge>
            </div>
          </div>

          {isIsolatedScope ? (
            <div className="flex items-start gap-2 rounded border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950">
              <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-amber-700" />
              <span>
                <strong className="font-semibold">
                  Isolated Perimeter ({activeScopeGroup}):
                </strong>{" "}
                {activeScopeMeta?.description} Metrics in{" "}
                <code className="font-mono">{activeReportingScope}</code> are
                kept strictly separated from peer-comparable{" "}
                <code className="font-mono">{getDefaultScopeForIndustry(industryId)}</code>{" "}
                series.
              </span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* 6-Metric Company Performance Strip */}
      <section
        aria-label="6-Metric Company Performance Strip"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6"
      >
        {coreMetrics.map((m) => {
          const ts = tsByMetric[m.id];
          const obs = ts?.growth_series?.find((g) => g.period === periodId);
          const isSelected = activeMetric === m.id;
          const isMargin = m.unit === "PERCENT";
          const deltaVal = isMargin ? obs?.qoq_pp_change : obs?.qoq_pct;
          const deltaLabel =
            deltaVal !== null && deltaVal !== undefined
              ? `QoQ ${isMargin ? formatPpChange(deltaVal) : formatPctChange(deltaVal)}`
              : undefined;

          return (
            <div
              key={m.id}
              className={cn(
                "rounded-md transition-colors",
                isSelected ? "ring-2 ring-[#1D4ED8]" : "",
              )}
            >
              <KpiCard
                label={m.label}
                value={
                  obs && obs.value !== null && obs.value !== undefined
                    ? formatMetricValue(obs.value, obs.unit)
                    : "N/A"
                }
                delta={deltaLabel}
                deltaTone={
                  deltaVal !== null && deltaVal !== undefined
                    ? deltaVal > 0
                      ? "positive"
                      : deltaVal < 0
                        ? "negative"
                        : "neutral"
                    : "neutral"
                }
                badge={isSelected ? "Active" : undefined}
                badgeVariant="primary"
                subtext={
                  obs?.value !== null && obs?.value !== undefined
                    ? `YoY ${isMargin ? formatPpChange(obs.yoy_pp_change) : formatPctChange(obs.yoy_pct)}`
                    : `Not disclosed in ${activeReportingScope}`
                }
                scopeLabel={activeReportingScope}
                onInspectEvidence={() =>
                  openEvidence({
                    kind: "slice",
                    title: `${getCompanyName(companyId)} · ${m.label} (${periodId})`,
                    companyId,
                    periodId,
                    metricId: m.id,
                    reportingScope: activeReportingScope,
                    scopeGroup: activeScopeGroup,
                    formula: obs?.formula,
                    diagnostics: ts?.diagnostics,
                    limitations: ts?.limitations,
                  })
                }
                className="h-full"
              />
            </div>
          );
        })}
      </section>

      {/* Interactive Metric Trajectory + CAGR Sufficiency Card */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-8">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>
                {activeMetricMeta?.label ?? activeMetric} Trajectory ·{" "}
                <span className="font-mono text-xs text-[#475569]">
                  {activeReportingScope}
                </span>
              </CardTitle>
              <CardDescription>
                Calendar-aligned quarterly trajectory with trailing 4Q moving
                average and anomaly markers
              </CardDescription>
            </div>
            <CardAction className="inline-flex rounded-md border border-[#E2E8F0] bg-slate-50 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setTrendMode("raw")}
                className={cn(
                  "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                  trendMode === "raw"
                    ? "bg-white text-[#0F172A] shadow-xs"
                    : "text-[#475569] hover:text-[#0F172A]",
                )}
              >
                Raw + 4Q MA
              </button>
              <button
                type="button"
                onClick={() => setTrendMode("indexed")}
                className={cn(
                  "cursor-pointer rounded-sm px-2.5 py-0.5 font-medium transition-colors",
                  trendMode === "indexed"
                    ? "bg-white text-[#0F172A] shadow-xs"
                    : "text-[#475569] hover:text-[#0F172A]",
                )}
              >
                Base-100
              </button>
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {chartMetrics.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setActiveMetric(m.id)}
                  className={cn(
                    "cursor-pointer rounded border px-2.5 py-1 text-xs font-medium transition-colors",
                    activeMetric === m.id
                      ? "border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]"
                      : "border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]",
                  )}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {activeTsLoading ? (
              <LoadingBlock rows={4} />
            ) : activeTrendSeries.length === 0 ? (
              <StateBanner
                variant="insufficient_data"
                title={`${activeMetricMeta?.label ?? activeMetric} Not Observed in ${activeReportingScope}`}
                code={activeTsResponse?.diagnostics?.[0]?.code ?? "NO_DATA_IN_SCOPE"}
                message={
                  activeTsResponse?.diagnostics?.[0]?.message ??
                  `${getCompanyName(companyId)} does not report ${activeMetric} inside reporting_scope '${activeReportingScope}'.`
                }
              />
            ) : (
              <TimeSeriesChart
                calendar={periods}
                series={activeTrendSeries}
                unit={
                  activeTsResponse?.unit ??
                  activeMetricMeta?.unit ??
                  "UNKNOWN"
                }
                isIndexed={trendMode === "indexed"}
                movingAveragePoints={activeMaOverlay}
                anomalies={activeTsResponse?.anomalies}
                height={290}
                onPointClick={(pt) =>
                  openEvidence({
                    kind: "slice",
                    title: `${getCompanyName(companyId)} · ${activeMetric} (${pt.period})`,
                    companyId,
                    periodId: pt.period,
                    metricId: activeMetric,
                    reportingScope: activeReportingScope,
                    scopeGroup: activeScopeGroup,
                  })
                }
              />
            )}
          </CardContent>
        </Card>

        {/* CAGR Sufficiency Card */}
        <Card className="xl:col-span-4">
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle>CAGR Sufficiency Gate</CardTitle>
              <CardDescription>
                Default strict gate: 8 quarters / 2.0 years
              </CardDescription>
            </div>
            <CardAction>
              <Badge
                variant={cagrResult?.status === "ok" ? "success" : "warning"}
                className="gap-1 font-mono text-[10px]"
              >
                {cagrResult?.status === "ok" ? (
                  <Unlock className="size-3" />
                ) : (
                  <Lock className="size-3" />
                )}
                <span>{cagrResult?.status ?? "insufficient_data"}</span>
              </Badge>
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-3">
            {cagrResult ? (
              cagrResult.status === "ok" ? (
                <div className="space-y-2.5">
                  <div className="rounded border border-[#E2E8F0] bg-slate-50/70 p-3">
                    <div className="text-[10px] font-semibold text-[#475569] uppercase">
                      Annualized Compound Growth ({formatPeriodShort(cagrResult.start_period)} → {formatPeriodShort(cagrResult.end_period)})
                    </div>
                    <div className="mt-1 font-mono text-2xl font-semibold text-[#0F172A] tabular-nums">
                      {formatPctChange(cagrResult.cagr_pct, 2)}
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-[#475569] tabular-nums">
                      {formatMetricValue(cagrResult.start_value, cagrResult.unit)}{" "}
                      →{" "}
                      {formatMetricValue(cagrResult.end_value, cagrResult.unit)}{" "}
                      ({formatNumber(cagrResult.years_elapsed, 2)} yrs ·{" "}
                      {cagrResult.periods_observed} obs)
                    </div>
                  </div>
                  <StateBanner
                    variant="warning"
                    title="Short-Horizon Override Active"
                    code="SHORT_HORIZON_CAGR_OVERRIDE"
                    message={
                      cagrResult.limitations?.[0] ??
                      cagrResult.diagnostics?.[0]?.message ??
                      "1-year short-horizon CAGR is sensitive to quarterly seasonality and base effects; default minimum is 8 quarters / 2.0 years."
                    }
                  />
                </div>
              ) : (
                <StateBanner
                  variant="insufficient_data"
                  title="CAGR Gated (Insufficient Multi-Year History)"
                  code={
                    cagrResult.diagnostics?.[0]?.code ??
                    "INSUFFICIENT_CAGR_HISTORY"
                  }
                  message={
                    cagrResult.diagnostics?.[0]?.message ??
                    `Observed ${cagrResult.periods_observed} periods (${formatNumber(cagrResult.years_elapsed, 2)} years), below the strict default threshold of 8 periods / 2.0 years.`
                  }
                />
              )
            ) : (
              <StateBanner
                variant="insufficient_data"
                title="No CAGR Observation Span"
                message={`No valid observations in '${activeReportingScope}' for ${activeMetric}.`}
              />
            )}

            <div className="rounded border border-[#E2E8F0] bg-slate-50/60 p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <div className="text-xs font-medium text-[#0F172A]">
                    1Y Short-Horizon Override
                  </div>
                  <div className="text-[11px] text-[#475569]">
                    Sets <code className="font-mono">min_periods=5</code>,{" "}
                    <code className="font-mono">min_years=1.0</code>
                  </div>
                </div>
                <Button
                  variant={cagrOverride ? "default" : "outline"}
                  size="xs"
                  onClick={() => setCagrOverride((v) => !v)}
                  aria-pressed={cagrOverride}
                >
                  {cagrOverride ? "Disable Override" : "Enable Override"}
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Historical QoQ & YoY Table + CAPEX Intensity (Telecom) or Banking Pillars */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className={isTelecom ? "xl:col-span-7" : "xl:col-span-12"}>
          <CardHeader>
            <CardTitle>
              Historical QoQ &amp; YoY Schedule ·{" "}
              {activeMetricMeta?.label ?? activeMetric}
            </CardTitle>
            <CardDescription>
              Calendar-aligned sequential and year-over-year changes inside{" "}
              <code className="font-mono">{activeReportingScope}</code>
            </CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            <DataTable
              data={historicalRows}
              columns={historicalColumns}
              compact
              className="rounded-none border-0"
              emptyMessage={`No quarterly observations recorded for ${activeMetric} in '${activeReportingScope}'.`}
            />
          </CardContent>
        </Card>

        {isTelecom ? (
          <Card className="xl:col-span-5">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>CAPEX &amp; CAPEX Intensity (%)</CardTitle>
                <CardDescription>
                  Unreported quarters preserved explicitly as NULL (never 0)
                </CardDescription>
              </div>
              <CardAction>
                {capexIntensityQuery.data ? (
                  <Badge variant="outline" className="font-mono text-[10px]">
                    {capexIntensityQuery.data.ok_count}/
                    {(capexIntensityQuery.data.ok_count ?? 0) +
                      (capexIntensityQuery.data.insufficient_data_count ?? 0)}{" "}
                    Valid
                  </Badge>
                ) : null}
              </CardAction>
            </CardHeader>
            <CardContent className="space-y-3">
              {capexIntensityQuery.isLoading ? (
                <LoadingBlock rows={3} />
              ) : capexIntensityQuery.error ? (
                <StateBanner
                  variant="warning"
                  title="CAPEX Intensity Unavailable"
                  message={capexIntensityQuery.error.message}
                />
              ) : !capexIntensityQuery.data ||
                capexIntensityQuery.data.ok_count === 0 ? (
                <StateBanner
                  variant="insufficient_data"
                  title={`${getCompanyName(companyId)} CAPEX Not Reported in ${activeScopeGroup}`}
                  code={
                    capexIntensityQuery.data?.diagnostics?.[0]?.code ??
                    "MISSING_CAPEX_DISCLOSURE"
                  }
                  message={
                    capexIntensityQuery.data?.diagnostics?.[0]?.message ??
                    `CAPEX intensity cannot be computed because ${getCompanyName(companyId)} does not disclose quarterly CAPEX in ${activeScopeGroup} (0/${capexIntensityQuery.data?.items?.length ?? 6} valid).`
                  }
                />
              ) : (
                <>
                  <TimeSeriesChart
                    calendar={periods}
                    series={capexIntensityChartSeries}
                    unit="PERCENT"
                    height={215}
                    ariaLabel="Historical CAPEX intensity chart"
                  />
                  {capexIntensityQuery.data.insufficient_data_count > 0 ? (
                    <div className="flex items-start gap-2 rounded border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950">
                      <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-700" />
                      <span>
                        Missing CAPEX intensity preserved as gap in:{" "}
                        <span className="font-mono font-semibold">
                          {(capexIntensityQuery.data.items ?? [])
                            .filter((i) => i.status !== "ok")
                            .map((i) => i.period)
                            .join(", ")}
                        </span>
                        .
                      </span>
                    </div>
                  ) : null}
                </>
              )}
            </CardContent>
          </Card>
        ) : null}
      </div>

      {!isTelecom ? (
        <BankingCompanyPillars companyId={companyId} scopeGroup={activeScopeGroup} />
      ) : null}

      {isTelecom ? (
        <>

      {/* Revenue Growth Decomposition */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Telecom Revenue Growth Decomposition ({activeReportingScope})
            </CardTitle>
            <CardDescription>
              Discrete attribution into Subscriber Effect, ARPU Effect, and
              Interaction Effect strictly within the same reporting scope
            </CardDescription>
          </div>
          <CardAction className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] text-[#475569]">Start:</span>
              <Select
                value={decompStart}
                onValueChange={handleDecompStartChange}
              >
                <SelectTrigger size="sm" className="min-w-[115px] font-mono">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {periods.slice(0, -1).map((p) => (
                    <SelectItem key={p.period_id} value={p.period_id}>
                      {formatPeriodShort(p.period_id, p.fiscal_period_code)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] text-[#475569]">End:</span>
              <Select value={decompEnd} onValueChange={setDecompEnd}>
                <SelectTrigger size="sm" className="min-w-[115px] font-mono">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {validDecompEndPeriods.map((p) => (
                    <SelectItem key={p.period_id} value={p.period_id}>
                      {formatPeriodShort(p.period_id, p.fiscal_period_code)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <MethodologyPopover
              title="Revenue Growth Decomposition"
              formula="Model_Rev = Subs(M) * ARPU(INR) * 0.3; dModel_Rev = Sub_Effect + ARPU_Effect + Interaction"
              methodology="Requires revenue, ARPU, and subscribers in the exact same (company_id, reporting_scope) at both endpoints. Blocks cross-scope mixing (e.g. RJIL revenue with JPL ARPU)."
              scopeLabel={activeReportingScope}
            />
          </CardAction>
        </CardHeader>
        <CardContent>
          {decompositionQuery.isLoading ? (
            <LoadingBlock rows={4} />
          ) : decompositionQuery.error ? (
            <StateBanner
              variant="warning"
              title="Decomposition Query Error"
              message={decompositionQuery.error.message}
            />
          ) : (decompositionQuery.data?.items?.length ?? 0) === 0 ? (
            <StateBanner
              variant="insufficient_data"
              title="No Decomposition Inputs in Selected Scope"
              message={`No revenue decomposition series observed for ${getCompanyName(companyId)} under reporting_scope '${activeReportingScope}'.`}
            />
          ) : (
            <div className="space-y-4">
              {decompositionQuery.data?.items?.map((item) => (
                <WaterfallDecompositionChart
                  key={`${item.company_id}-${item.reporting_scope}`}
                  item={item}
                />
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Ind AS 116 vs Pre-Ind AS 116 Cash EBITDA Wedge */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>
              Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA Reconciliation
            </CardTitle>
            <CardDescription>
              Quantifies lease capitalization margin wedge (pp) and implied
              lease adjustment (INR Cr) without mixing accounting regimes
            </CardDescription>
          </div>
          <CardAction>
            <MethodologyPopover
              title="Ind AS 116 Accounting Wedge"
              formula="Wedge (pp) = Post-Ind AS 116 Margin (%) - Pre-Ind AS 116 Cash Margin (%)"
              methodology="Vodafone Idea reports both Ind AS 116 consolidated results and Pre-Ind AS 116 Cash EBITDA. Peers do not disclose standalone Cash EBITDA."
              scopeLabel="pre_indas116_cash vs. india_operator_reported"
              sourcesCount={indAsQuery.data?.sources?.length}
              onInspectSources={() =>
                openEvidence({
                  kind: "sources",
                  title: `Ind AS 116 Reconciliation Sources (${getCompanyName(companyId)})`,
                  sources: indAsQuery.data?.sources ?? [],
                  diagnostics: indAsQuery.data?.diagnostics,
                  limitations: indAsQuery.data?.limitations,
                })
              }
            />
          </CardAction>
        </CardHeader>
        <CardContent>
          {indAsQuery.isLoading ? (
            <LoadingBlock rows={3} />
          ) : indAsQuery.error ? (
            <StateBanner
              variant="warning"
              title="Ind AS 116 Reconciliation Unavailable"
              message={indAsQuery.error.message}
            />
          ) : indAsQuery.data ? (
            <IndAsWedgeChart response={indAsQuery.data} />
          ) : null}
        </CardContent>
      </Card>
        </>
      ) : null}

      {/* Related Deterministic Insights & Supporting Source Documents */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-5">
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle>
                Related Insights ({insightsQuery.data?.total ?? 0})
              </CardTitle>
              <CardDescription>
                Deterministic findings citing {getCompanyName(companyId)}
              </CardDescription>
            </div>
            <CardAction>
              <Button asChild variant="outline" size="xs">
                <Link href={buildHref("/intelligence", { company: companyId })}>
                  View Feed
                </Link>
              </Button>
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-2.5">
            {insightsQuery.isLoading ? (
              <LoadingBlock rows={3} />
            ) : (insightsQuery.data?.items?.length ?? 0) === 0 ? (
              <StateBanner
                variant="empty"
                title="No Company Insights"
                message={`No deterministic insights tagged directly to ${getCompanyName(companyId)}.`}
              />
            ) : (
              insightsQuery.data?.items?.map((ins) => (
                <div
                  key={ins.insight_id}
                  className="space-y-1.5 rounded border border-[#E2E8F0] bg-slate-50/40 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="outline" className="font-mono text-[10px]">
                      {ins.category}
                    </Badge>
                    <span className="font-mono text-[10px] text-[#475569]">
                      {ins.period_range}
                    </span>
                  </div>
                  <div className="text-xs font-semibold text-[#0F172A]">
                    {ins.headline}
                  </div>
                  <p className="text-[11px] leading-relaxed text-[#475569]">
                    {ins.business_observation}
                  </p>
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
                    <span>Inspect Evidence ({ins.sources?.length ?? 0})</span>
                  </Button>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card className="xl:col-span-7">
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle>
                Primary Filing Provenance ({sourcesQuery.data?.total ?? 0})
              </CardTitle>
              <CardDescription>
                Cached regulatory &amp; investor disclosures with SHA-256
                checksums
              </CardDescription>
            </div>
            <CardAction>
              <Button asChild variant="outline" size="xs">
                <Link href={buildHref("/evidence", { company: companyId })}>
                  Open Evidence Explorer
                </Link>
              </Button>
            </CardAction>
          </CardHeader>
          <CardContent className="p-0">
            {sourcesQuery.isLoading ? (
              <div className="p-4">
                <LoadingBlock rows={4} />
              </div>
            ) : (
              <DataTable
                data={sourcesQuery.data?.items ?? []}
                columns={sourceColumns}
                compact
                pageSize={6}
                className="rounded-none border-0"
                emptyMessage={`No primary filings cataloged for ${getCompanyName(companyId)}.`}
              />
            )}
          </CardContent>
        </Card>
      </div>

      {/* Diagnostics & Limitations */}
      <Card className="border-[#E2E8F0]">
        <CardHeader className="flex flex-row items-center justify-between gap-2 pb-3">
          <div>
            <CardTitle className="text-sm">
              Part 2 Corporate Disclosures, Actions & Earnings Calendar
            </CardTitle>
            <CardDescription>
              Explore real-time NSE filings, dividend/split history, event-window market reactions, and indexed document RAG passages for {getCompanyName(companyId)}.
            </CardDescription>
          </div>
          <Button asChild variant="outline" size="xs">
            <Link href="/corporate">Open Corporate Workspace</Link>
          </Button>
        </CardHeader>
      </Card>

      <DiagnosticsPanel
        diagnostics={allDiagnostics}
        limitations={allLimitations}
      />
    </div>
  );
}
