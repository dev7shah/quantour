"use client";

import { Suspense, useCallback, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Code2,
  Cpu,
  FileSearch,
  RotateCcw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { MethodologyPopover } from "@/components/common/MethodologyPopover";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardFooter,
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
  useCompanies,
  useInsights,
  useMetrics,
  usePeriods,
  useScopes,
} from "@/lib/api/queries";
import type {
  InsightCategory,
  InsightItemModel,
  SupportingMetricItem,
} from "@/lib/api/types";
import {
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
} from "@/lib/format";

const INSIGHT_CATEGORY_META: Record<
  InsightCategory,
  {
    label: string;
    badgeVariant:
      | "primary"
      | "secondary"
      | "success"
      | "warning"
      | "destructive"
      | "outline";
  }
> = {
  growth_divergence: { label: "Growth Divergence", badgeVariant: "primary" },
  monetization: { label: "Monetization", badgeVariant: "success" },
  margin_dynamics: { label: "Margin Dynamics", badgeVariant: "warning" },
  peer_leadership: { label: "Peer Leadership", badgeVariant: "primary" },
  market_structure: { label: "Market Structure", badgeVariant: "secondary" },
  capital_intensity: { label: "Capital Intensity", badgeVariant: "destructive" },
  accounting_reconciliation: {
    label: "Accounting Reconciliation",
    badgeVariant: "outline",
  },
  funding_growth: { label: "Funding & Loan Growth", badgeVariant: "primary" },
  margin_spread: { label: "NII & NIM Spread", badgeVariant: "warning" },
  asset_quality: { label: "Asset Quality & NPA", badgeVariant: "destructive" },
  capital_adequacy: { label: "Capital Adequacy", badgeVariant: "success" },
  operating_efficiency: { label: "Operating Efficiency", badgeVariant: "outline" },
  sector_context: { label: "RBI Macro Context", badgeVariant: "secondary" },
};

const TELECOM_METRIC_FILTER_OPTIONS = [
  { id: "revenue", label: "Operating Revenue" },
  { id: "arpu", label: "Monthly ARPU" },
  { id: "ebitda_margin", label: "EBITDA Margin" },
  { id: "capex", label: "Capital Expenditure (CAPEX)" },
  { id: "subscribers", label: "Subscribers" },
  { id: "market_share", label: "TRAI Market Share / HHI" },
] as const;

const METRIC_DISPLAY_NAMES: Record<string, string> = {
  revenue: "Revenue",
  subscribers: "Subscribers",
  arpu: "ARPU",
  arpu_inr: "ARPU",
  arpu_yoy_pct: "ARPU YoY",
  subscribers_yoy_pct: "Subscribers YoY",
  revenue_qoq_pct: "Revenue QoQ",
  ebitda_margin: "EBITDA Margin",
  ebitda_margin_pp_change: "EBITDA Margin Δ",
  arpu_effect_inr_cr: "ARPU Effect",
  subscriber_effect_inr_cr: "Subscriber Effect",
  deposits: "Total Deposits",
  advances: "Net Advances (Schedule 9)",
  net_interest_income: "Net Interest Income (NII)",
  net_interest_margin: "Net Interest Margin (NIM)",
  profit_after_tax: "Profit After Tax (PAT)",
  gross_npa_ratio: "Gross NPA Ratio",
  net_npa_ratio: "Net NPA Ratio",
  provision_coverage_ratio: "Provision Coverage Ratio",
  casa_ratio: "CASA Ratio",
  credit_to_deposit_ratio: "Credit-to-Deposit Ratio",
  cost_to_income_ratio: "Cost-to-Income Ratio",
  roa: "Return on Assets (ROA)",
  crar: "CRAR (Basel III)",
  cet1_ratio: "CET1 Ratio",
};

interface NormalizedChip {
  key: string;
  label: string;
  value: string;
  subtext?: string;
}

function formatSupportingMetricChips(
  items: SupportingMetricItem[],
  fallbackUnit?: string,
): {
  chips: NormalizedChip[];
  indAsRows: SupportingMetricItem[];
} {
  const chips: NormalizedChip[] = [];
  const indAsRows: SupportingMetricItem[] = [];

  for (let i = 0; i < items.length; i += 1) {
    const sm = items[i];
    if (!sm) continue;

    // 1. Ind AS 116 multi-quarter reconciliation rows
    if (
      sm.accounting_margin_wedge_pp !== null &&
      sm.accounting_margin_wedge_pp !== undefined
    ) {
      indAsRows.push(sm);
      continue;
    }

    // 2. Market concentration & HHI bounds
    if (
      sm.hhi_lower_bound !== null &&
      sm.hhi_lower_bound !== undefined &&
      sm.hhi_upper_bound !== null &&
      sm.hhi_upper_bound !== undefined
    ) {
      chips.push({
        key: `hhi-lb-${i}`,
        label: "HHI Lower Bound",
        value: `${formatHhi(sm.hhi_lower_bound)} pts`,
        subtext: sm.period ? formatPeriodShort(sm.period) : undefined,
      });
      chips.push({
        key: `hhi-ub-${i}`,
        label: "HHI Upper Bound",
        value: `${formatHhi(sm.hhi_upper_bound)} pts`,
        subtext: "Assumes uncovered share in 1 entity",
      });
      if (
        sm.covered_share_sum !== null &&
        sm.covered_share_sum !== undefined
      ) {
        chips.push({
          key: `hhi-cov-${i}`,
          label: "Covered Top-3 Share",
          value: formatPercent(sm.covered_share_sum, 2),
          subtext: "Sum of validated shares",
        });
      }
      if (sm.operator_shares) {
        for (const [op, share] of Object.entries(sm.operator_shares)) {
          chips.push({
            key: `op-share-${op}-${i}`,
            label: `${getCompanyName(op)} Share`,
            value: formatPercent(share, 2),
          });
        }
      }
      continue;
    }

    // 3. CAPEX intensity surge
    if (
      sm.capex_intensity_pct !== null &&
      sm.capex_intensity_pct !== undefined
    ) {
      chips.push({
        key: `capex-${i}`,
        label: "Quarterly CAPEX",
        value: formatInrCrore(sm.capex_cr, 1),
        subtext: sm.period ? formatPeriodShort(sm.period) : undefined,
      });
      chips.push({
        key: `rev-${i}`,
        label: "Operating Revenue",
        value: formatInrCrore(sm.revenue_cr, 1),
      });
      chips.push({
        key: `int-${i}`,
        label: "CAPEX Intensity",
        value: formatPercent(sm.capex_intensity_pct, 2),
        subtext: "CAPEX / Revenue",
      });
      continue;
    }

    // 4. Peer leadership entry
    if (sm.rank !== null && sm.rank !== undefined && sm.company_id) {
      chips.push({
        key: `rank-${sm.company_id}-${i}`,
        label: `#${sm.rank} ${getCompanyName(sm.company_id)}`,
        value: formatMetricValue(sm.value, sm.unit ?? fallbackUnit),
        subtext:
          sm.peer_mean !== null && sm.peer_mean !== undefined
            ? `Peer mean: ${formatMetricValue(sm.peer_mean, sm.unit ?? fallbackUnit)}`
            : sm.reporting_scope ?? undefined,
      });
      continue;
    }

    // 5. Generic metric / growth / effect item
    const metricId = sm.metric_id ?? "metric";
    const label =
      METRIC_DISPLAY_NAMES[metricId] ?? metricId.replaceAll("_", " ");
    const unitUpper = (sm.unit ?? fallbackUnit ?? "").toUpperCase();

    let formattedValue = "—";
    if (unitUpper === "PERCENTAGE_POINTS" || metricId.endsWith("_pp_change")) {
      formattedValue = formatPpChange(sm.value, 2);
    } else if (
      metricId.includes("yoy_pct") ||
      metricId.includes("qoq_pct")
    ) {
      formattedValue = formatPctChange(sm.value, 2);
    } else if (unitUpper === "INR_PER_USER_MONTH") {
      formattedValue = formatArpu(sm.value, 1);
    } else if (unitUpper === "INR_CRORE") {
      formattedValue = formatInrCrore(sm.value, 1);
    } else {
      formattedValue = formatMetricValue(sm.value, sm.unit ?? fallbackUnit);
    }

    const subtextParts: string[] = [];
    if (sm.yoy_pct !== null && sm.yoy_pct !== undefined) {
      subtextParts.push(`${formatPctChange(sm.yoy_pct, 2)} YoY`);
    }
    if (sm.period) {
      subtextParts.push(sm.period);
    }

    chips.push({
      key: `${metricId}-${i}`,
      label,
      value: formattedValue,
      subtext: subtextParts.length > 0 ? subtextParts.join(" · ") : undefined,
    });
  }

  return { chips, indAsRows };
}

function InsightResearchCard({ insight }: { insight: InsightItemModel }) {
  const { openEvidence } = useEvidenceDrawer();
  const [expanded, setExpanded] = useState(false);

  const catMeta = INSIGHT_CATEGORY_META[insight.category] ?? {
    label: insight.category,
    badgeVariant: "secondary" as const,
  };
  const companyColor = getCompanyColor(insight.company_id);
  const { chips, indAsRows } = useMemo(
    () => formatSupportingMetricChips(insight.supporting_metrics ?? []),
    [insight.supporting_metrics],
  );
  const sources = insight.sources ?? [];
  const limitations = insight.limitations ?? [];

  const handleInspectEvidence = (focusSourceId?: string) => {
    const orderedSources = focusSourceId
      ? [
          ...sources.filter((s) => s.source_id === focusSourceId),
          ...sources.filter((s) => s.source_id !== focusSourceId),
        ]
      : sources;

    openEvidence({
      kind: "sources",
      title: insight.headline,
      subtitle: `${insight.rule_id} · ${getCompanyName(insight.company_id)} · ${insight.period_range}`,
      formula: insight.formula,
      methodology: insight.calculation_methodology,
      sources: orderedSources,
      limitations,
    });
  };

  return (
    <Card className="border-[#E2E8F0] bg-white transition-colors hover:border-slate-300">
      <CardHeader className="gap-2 bg-slate-50/50">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline" className="font-mono text-[10px]">
              {insight.rule_id}
            </Badge>
            <Badge variant={catMeta.badgeVariant}>{catMeta.label}</Badge>
            <Badge variant="secondary" className="gap-1.5">
              <span
                className="inline-block h-2 w-2 rounded-full"
                style={{ backgroundColor: companyColor }}
                aria-hidden="true"
              />
              {getCompanyName(insight.company_id)}
            </Badge>
            <Badge variant="secondary" className="font-mono text-[10px]">
              {getScopeGroupShortLabel(insight.scope_group)} ·{" "}
              {insight.reporting_scope}
            </Badge>
            <Badge variant="outline" className="font-mono text-[10px]">
              {insight.period_range}
            </Badge>
          </div>

          <div className="flex items-center gap-1.5">
            <MethodologyPopover
              title={insight.rule_id}
              formula={insight.formula}
              methodology={insight.calculation_methodology}
              scopeLabel={`${getScopeGroupLabel(insight.scope_group)} (${insight.reporting_scope})`}
              limitations={limitations}
              sourcesCount={sources.length}
              onInspectSources={() => handleInspectEvidence()}
              triggerLabel="Methodology"
            />
            <Button
              variant="default"
              size="xs"
              onClick={() => handleInspectEvidence()}
            >
              <FileSearch className="size-3" />
              Inspect Evidence ({sources.length})
            </Button>
          </div>
        </div>

        <CardTitle className="text-[15px] leading-snug text-[#0F172A]">
          {insight.headline}
        </CardTitle>
      </CardHeader>

      <CardContent className="space-y-4">
        <p className="text-xs leading-relaxed text-[#0F172A]">
          {insight.business_observation}
        </p>

        {/* Supporting Metrics Strip */}
        {chips.length > 0 ? (
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
            {chips.map((chip) => (
              <div
                key={chip.key}
                className="rounded border border-[#E2E8F0] bg-[#F6F8FA] px-3 py-2"
              >
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  {chip.label}
                </div>
                <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-[#0F172A]">
                  {chip.value}
                </div>
                {chip.subtext ? (
                  <div className="mt-0.5 font-mono text-[10px] text-[#475569]">
                    {chip.subtext}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}

        {/* Ind AS 116 Multi-Quarter Supporting Table */}
        {indAsRows.length > 0 ? (
          <div className="overflow-x-auto rounded border border-[#E2E8F0]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#E2E8F0] bg-[#F6F8FA] text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                <tr>
                  <th className="px-3 py-2">Quarter</th>
                  <th className="px-3 py-2 text-right">Post-Ind AS 116</th>
                  <th className="px-3 py-2 text-right">Pre-Ind AS 116 Cash</th>
                  <th className="px-3 py-2 text-right">Implied Lease Adj</th>
                  <th className="px-3 py-2 text-right">Margin Wedge</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0] font-mono tabular-nums">
                {indAsRows.map((row, idx) => (
                  <tr key={`${row.period ?? idx}`} className="hover:bg-slate-50">
                    <td className="px-3 py-1.5 font-medium text-[#0F172A]">
                      {formatPeriodShort(row.period)} · {row.period}
                    </td>
                    <td className="px-3 py-1.5 text-right text-[#0F172A]">
                      {formatPercent(row.post_indas116_margin_pct, 1)} (
                      {formatInrCrore(row.post_indas116_ebitda_cr, 0)})
                    </td>
                    <td className="px-3 py-1.5 text-right text-[#0F172A]">
                      {formatPercent(row.pre_indas116_cash_margin_pct, 1)} (
                      {formatInrCrore(row.pre_indas116_cash_ebitda_cr, 0)})
                    </td>
                    <td className="px-3 py-1.5 text-right text-[#475569]">
                      {formatInrCrore(row.implied_lease_adjustment_cr, 1)}
                    </td>
                    <td className="px-3 py-1.5 text-right font-semibold text-amber-800">
                      {formatPpChange(row.accounting_margin_wedge_pp, 2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        {/* Formula & Expandable Methodology / Limitations */}
        <div className="rounded-md border border-[#E2E8F0] bg-[#F6F8FA]">
          <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <Code2 className="size-3.5 shrink-0 text-[#1D4ED8]" />
              <code className="truncate font-mono text-[11px] text-[#0F172A]">
                {insight.formula}
              </code>
            </div>
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-[#1D4ED8] hover:underline cursor-pointer"
            >
              {expanded ? (
                <>
                  Hide Methodology & Caveats
                  <ChevronUp className="size-3.5" />
                </>
              ) : (
                <>
                  Show Methodology & Caveats ({limitations.length})
                  <ChevronDown className="size-3.5" />
                </>
              )}
            </button>
          </div>

          {expanded ? (
            <div className="space-y-3 border-t border-[#E2E8F0] bg-white px-3 py-3 text-xs">
              <div>
                <div className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  <BookOpen className="size-3 text-[#1D4ED8]" />
                  <span>Deterministic Calculation Methodology</span>
                </div>
                <p className="leading-relaxed text-[#0F172A]">
                  {insight.calculation_methodology}
                </p>
              </div>

              <div>
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Exact Rule Formula
                </div>
                <pre className="overflow-x-auto rounded border border-[#E2E8F0] bg-[#F6F8FA] px-2.5 py-2 font-mono text-[11px] text-[#0F172A]">
                  {insight.formula}
                </pre>
              </div>

              {limitations.length > 0 ? (
                <div>
                  <div className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-amber-800">
                    <ShieldAlert className="size-3" />
                    <span>Explicit Limitations & Scope Caveats</span>
                  </div>
                  <ul className="list-disc space-y-1 pl-4 text-xs text-[#475569]">
                    {limitations.map((lim, idx) => (
                      <li key={idx}>{lim}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        {/* Source Citations Pills */}
        {sources.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Sources:
            </span>
            {sources.map((src, idx) => (
              <button
                key={`${src.source_id}-${src.page_number ?? "na"}-${idx}`}
                type="button"
                onClick={() => handleInspectEvidence(src.source_id)}
                className="inline-flex items-center gap-1 rounded border border-[#CBD5E1] bg-white px-2 py-0.5 font-mono text-[11px] text-[#0F172A] transition-colors hover:border-[#1D4ED8] hover:bg-blue-50/50 hover:text-[#1D4ED8] cursor-pointer"
                title={src.title}
              >
                <span>{src.source_id}</span>
                {src.page_number !== null && src.page_number !== undefined ? (
                  <span className="text-[#475569]">· p.{src.page_number}</span>
                ) : null}
              </button>
            ))}
          </div>
        ) : null}
      </CardContent>

      <CardFooter className="justify-between gap-2 bg-slate-50/40 text-[11px]">
        <div className="flex items-center gap-1.5 text-[#475569]">
          <AlertCircle className="size-3.5 shrink-0 text-[#475569]" />
          <span>{insight.non_causal_note}</span>
        </div>
        <span className="hidden font-mono text-[10px] text-[#475569] sm:inline">
          {insight.insight_id}
        </span>
      </CardFooter>
    </Card>
  );
}

function IntelligencePageContent() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { industryId, periodId: globalPeriodId, scopeGroup: globalScopeGroup } =
    useGlobalFilters();

  const companyFilter = searchParams.get("company_id") ?? "all";
  const metricFilter = searchParams.get("metric_id") ?? "all";
  const categoryFilter = searchParams.get("category") ?? "all";
  const periodFilter = searchParams.get("insight_period") ?? "all";
  const scopeFilter = searchParams.get("insight_scope") ?? "all";

  const syncUrlParam = useCallback(
    (key: string, value: string) => {
      const next = new URLSearchParams(searchParams.toString());
      if (!value || value === "all") {
        next.delete(key);
      } else {
        next.set(key, value);
      }
      const qs = next.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  const handleResetFilters = useCallback(() => {
    const next = new URLSearchParams(searchParams.toString());
    next.delete("company_id");
    next.delete("metric_id");
    next.delete("category");
    next.delete("insight_period");
    next.delete("insight_scope");
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [pathname, router, searchParams]);

  const { data: companiesData } = useCompanies(industryId);
  const { data: metricsData } = useMetrics(industryId);
  const { data: periodsData } = usePeriods(industryId);
  const { data: scopesData } = useScopes(industryId);

  const metricFilterOptions = useMemo(() => {
    const items = metricsData?.items ?? [];
    if (items.length > 0) {
      return items.map((m) => ({ id: m.metric_id, label: m.metric_name }));
    }
    return [...TELECOM_METRIC_FILTER_OPTIONS];
  }, [metricsData?.items]);

  const {
    data: insightsData,
    isLoading,
    isError,
    error,
    refetch,
  } = useInsights({
    industry_id: industryId,
    company_id: companyFilter === "all" ? undefined : companyFilter,
    metric_id: metricFilter === "all" ? undefined : metricFilter,
    category:
      categoryFilter === "all"
        ? undefined
        : (categoryFilter as InsightCategory),
    period_id: periodFilter === "all" ? undefined : periodFilter,
    scope_group: scopeFilter === "all" ? undefined : scopeFilter,
  });

  const companyOptions = useMemo(() => {
    const items = companiesData?.items ?? [];
    const base = items.map((c) => ({
      id: c.company_id,
      label: `${c.company_name} (${c.company_id})`,
    }));
    if (!base.some((b) => b.id === "sector_top3")) {
      base.push({
        id: "sector_top3",
        label: "Covered Top-3 Operators (sector_top3)",
      });
    }
    return base;
  }, [companiesData]);

  const periodOptions = useMemo(() => {
    const items = periodsData?.items ?? [];
    return [...items].sort((a, b) => b.period_seq - a.period_seq);
  }, [periodsData]);

  const scopeOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const [k, meta] of Object.entries(SCOPE_GROUP_METADATA)) {
      map.set(k, meta.shortLabel);
    }
    for (const g of scopesData?.scope_groups ?? []) {
      if (!map.has(g.scope_group)) {
        map.set(g.scope_group, getScopeGroupShortLabel(g.scope_group));
      }
    }
    map.set("reconciliation_only", "Ind AS 116 Reconciliation");
    return Array.from(map.entries()).map(([id, label]) => ({ id, label }));
  }, [scopesData]);

  const items = insightsData?.items ?? [];
  const hasActiveLocalFilter =
    companyFilter !== "all" ||
    metricFilter !== "all" ||
    categoryFilter !== "all" ||
    periodFilter !== "all" ||
    scopeFilter !== "all";

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Research Intelligence
            </h1>
            <Badge variant="primary" className="gap-1 font-mono text-[10px]">
              <Cpu className="size-3" />
              Zero-LLM Deterministic Engine
            </Badge>
          </div>
          <p className="text-xs text-[#475569]">
            Rule-triggered analytical findings computed strictly over validated,
            scope-isolated DuckDB views with verbatim PDF citations.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Badge variant="secondary" className="font-mono text-xs">
            {insightsData
              ? `${insightsData.total} Finding${insightsData.total === 1 ? "" : "s"}`
              : "Loading…"}
          </Badge>
        </div>
      </div>

      {/* Zero-LLM Deterministic Banner & Non-Causal Disclaimer */}
      <StateBanner
        variant="info"
        title="Zero-LLM Deterministic Rules & Non-Causal Methodology"
        message={
          insightsData?.non_causal_disclaimer ??
          "Zero generative AI or LLM inference is used. Every finding is triggered by reproducible deterministic SQL/Python rules backed by primary filings; numerical co-movement or period deltas do not establish causal proof."
        }
        code="DETERMINISTIC_RULES_V1"
      />

      {/* Filter Bar */}
      <Card className="border-[#E2E8F0] bg-white">
        <CardContent className="space-y-3 p-3.5">
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
            {/* Company Filter */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Company / Entity
              </label>
              <Select
                value={companyFilter}
                onValueChange={(v) => syncUrlParam("company_id", v)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Companies & Sector</SelectItem>
                  {companyOptions.map((opt) => (
                    <SelectItem key={opt.id} value={opt.id}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Metric Filter */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Metric
              </label>
              <Select
                value={metricFilter}
                onValueChange={(v) => syncUrlParam("metric_id", v)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Metrics</SelectItem>
                  {metricFilterOptions.map((opt) => (
                    <SelectItem key={opt.id} value={opt.id}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Category Filter */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Insight Category
              </label>
              <Select
                value={categoryFilter}
                onValueChange={(v) => syncUrlParam("category", v)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All 7 Rule Categories</SelectItem>
                  {(
                    Object.entries(INSIGHT_CATEGORY_META) as [
                      InsightCategory,
                      { label: string },
                    ][]
                  ).map(([catId, meta]) => (
                    <SelectItem key={catId} value={catId}>
                      {meta.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Period Filter */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Reporting Period
              </label>
              <Select
                value={periodFilter}
                onValueChange={(v) => syncUrlParam("insight_period", v)}
              >
                <SelectTrigger className="w-full font-mono">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Periods / Ranges</SelectItem>
                  {periodOptions.map((p) => (
                    <SelectItem key={p.period_id} value={p.period_id}>
                      {formatPeriodShort(p.period_id, p.fiscal_period_code)} ·{" "}
                      {p.period_id}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Scope Group Filter */}
            <div className="space-y-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Scope Group
              </label>
              <Select
                value={scopeFilter}
                onValueChange={(v) => syncUrlParam("insight_scope", v)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Scope Perimeters</SelectItem>
                  {scopeOptions.map((opt) => (
                    <SelectItem key={opt.id} value={opt.id}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2.5">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[#475569]">
              <Sparkles className="size-3.5 text-[#1D4ED8]" />
              <span>Quick sync with TopBar:</span>
              <Button
                variant={periodFilter === globalPeriodId ? "secondary" : "outline"}
                size="xs"
                onClick={() => {
                  const next =
                    periodFilter === globalPeriodId ? "all" : globalPeriodId;
                  syncUrlParam("insight_period", next);
                }}
              >
                Period: {formatPeriodShort(globalPeriodId)} ({globalPeriodId})
              </Button>
              <Button
                variant={scopeFilter === globalScopeGroup ? "secondary" : "outline"}
                size="xs"
                onClick={() => {
                  const next =
                    scopeFilter === globalScopeGroup ? "all" : globalScopeGroup;
                  syncUrlParam("insight_scope", next);
                }}
              >
                Scope: {getScopeGroupShortLabel(globalScopeGroup)}
              </Button>
            </div>

            {hasActiveLocalFilter ? (
              <Button variant="ghost" size="xs" onClick={handleResetFilters}>
                <RotateCcw className="size-3" />
                Reset Filters
              </Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {/* Insights Feed */}
      {isLoading ? (
        <div className="space-y-4">
          <LoadingBlock title="Evaluating deterministic insight rules…" rows={5} />
          <LoadingBlock rows={4} />
        </div>
      ) : isError ? (
        <StateBanner
          variant="error"
          title="Unable to load Research Intelligence"
          message={
            error?.message ?? "Failed to query /api/v1/insights endpoint."
          }
          code={error?.code}
          actionLabel="Retry"
          onAction={() => void refetch()}
        />
      ) : items.length === 0 ? (
        <StateBanner
          variant="empty"
          title="No deterministic insights match these filters"
          message="Try broadening Company, Metric, Category, Reporting Period, or Scope Group filters—remembering that Ind AS 116 reconciliation uses scope_group='reconciliation_only' and TRAI HHI uses 'trai_regulatory_wireless'."
          actionLabel="Reset Filters"
          onAction={handleResetFilters}
        />
      ) : (
        <div className="space-y-4">
          {items.map((insight) => (
            <InsightResearchCard key={insight.insight_id} insight={insight} />
          ))}
        </div>
      )}
    </div>
  );
}

export default function IntelligencePage() {
  return (
    <Suspense
      fallback={
        <LoadingBlock title="Initializing Research Intelligence…" rows={5} />
      }
    >
      <IntelligencePageContent />
    </Suspense>
  );
}
