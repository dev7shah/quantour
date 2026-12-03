"use client";

import { useEffect, useMemo, useState } from "react";
import { Menu } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  useDatasetMeta,
  useHealth,
  useIndustries,
  usePeriods,
  useScopes,
} from "@/lib/api/queries";
import {
  getScopeGroupLabel,
  getScopeGroupShortLabel,
  SCOPE_GROUP_METADATA,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { formatDate, formatPeriodShort } from "@/lib/format";
import { loadStaticOverviewSnapshot, type StaticOverviewSnapshot } from "@/lib/staticFallback";
import { cn } from "@/lib/utils";

const DEFAULT_FALLBACK_INDUSTRIES = [
  { industry_id: "telecom", industry_name: "Indian Telecommunications" },
  { industry_id: "banking", industry_name: "Indian Banking" },
];

const DEFAULT_FALLBACK_PERIODS = [
  "2026-Q3",
  "2026-Q2",
  "2026-Q1",
  "2025-Q4",
  "2025-Q3",
  "2025-Q2",
];

const DEFAULT_SCOPE_GROUPS_BY_INDUSTRY: Record<string, string[]> = {
  telecom: [
    "india_operator_reported",
    "jpl_digital_consolidated",
    "airtel_consolidated_group",
    "trai_regulatory_wireless",
  ],
  banking: [
    "banking_standalone",
    "banking_consolidated",
    "hdfc_non_annualised_roa",
  ],
};

interface TopBarProps {
  onOpenMobileNav?: () => void;
}

export function TopBar({ onOpenMobileNav }: TopBarProps) {
  const {
    industryId,
    periodId,
    scopeGroup,
    setIndustryId,
    setPeriodId,
    setScopeGroup,
  } = useGlobalFilters();

  const { data: health, isLoading: healthLoading, isError: healthError } = useHealth();
  const { data: datasetMeta } = useDatasetMeta();
  const { data: industriesData, isError: industriesError } = useIndustries();
  const { data: periodsData, isError: periodsError } = usePeriods(industryId);
  const { data: scopesData, isError: scopesError } = useScopes(industryId);
  const [staticFallback, setStaticFallback] = useState<StaticOverviewSnapshot | null>(null);

  useEffect(() => {
    if (!healthError && !industriesError && !periodsError && !scopesError) {
      return;
    }
    let active = true;
    void loadStaticOverviewSnapshot().then((snap) => {
      if (active && snap) {
        setStaticFallback(snap);
      }
    });
    return () => {
      active = false;
    };
  }, [healthError, industriesError, periodsError, scopesError]);

  const industryOptions = useMemo(() => {
    const items = industriesData?.items ?? [];
    if (items.length > 0) return items;
    const snapItems = staticFallback?.industries?.items ?? [];
    if (snapItems.length > 0) return snapItems;
    if (DEFAULT_FALLBACK_INDUSTRIES.some((i) => i.industry_id === industryId)) {
      return DEFAULT_FALLBACK_INDUSTRIES;
    }
    return [
      ...DEFAULT_FALLBACK_INDUSTRIES,
      { industry_id: industryId, industry_name: industryId },
    ];
  }, [industriesData, staticFallback, industryId]);

  const periodOptions = useMemo(() => {
    const items = periodsData?.items ?? [];
    if (items.length > 0) {
      return [...items].sort((a, b) => b.period_seq - a.period_seq);
    }
    const snapPeriods = staticFallback?.periods?.[industryId]?.items ?? [];
    if (snapPeriods.length > 0) {
      return [...snapPeriods].sort((a, b) => b.period_seq - a.period_seq);
    }
    const ids = DEFAULT_FALLBACK_PERIODS.includes(periodId)
      ? DEFAULT_FALLBACK_PERIODS
      : [periodId, ...DEFAULT_FALLBACK_PERIODS];
    return ids.map((pid) => ({
      period_id: pid,
      fiscal_period_code: null as string | null,
      period_label: pid,
    }));
  }, [periodsData, staticFallback, industryId, periodId]);

  const scopeOptions = useMemo(() => {
    const groups = scopesData?.scope_groups ?? [];
    if (groups.length > 0) {
      return groups.map((g) => ({
        scope_group: g.scope_group,
        label: getScopeGroupShortLabel(g.scope_group),
        fullLabel: getScopeGroupLabel(g.scope_group),
        peerComparable:
          SCOPE_GROUP_METADATA[g.scope_group]?.peerComparable ??
          (g.observed_companies?.length ?? 0) > 1,
      }));
    }
    const fallbackGroupIds = DEFAULT_SCOPE_GROUPS_BY_INDUSTRY[industryId] ?? [scopeGroup];
    const uniqueGroups = fallbackGroupIds.includes(scopeGroup)
      ? fallbackGroupIds
      : [scopeGroup, ...fallbackGroupIds];
    return uniqueGroups.map((sg) => {
      const meta = SCOPE_GROUP_METADATA[sg];
      return {
        scope_group: sg,
        label: meta?.shortLabel ?? sg,
        fullLabel: meta?.label ?? sg,
        peerComparable: meta?.peerComparable ?? true,
      };
    });
  }, [scopesData, industryId, scopeGroup]);

  const apiHealthy = Boolean(health?.status === "ok" && health.database_ready);

  return (
    <header
      data-slot="topbar"
      className="no-print sticky top-0 z-30 flex min-h-12 flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] bg-white px-4 py-1.5"
    >
      <div className="flex flex-wrap items-center gap-2 sm:gap-3">
        {/* Mobile navigation drawer trigger */}
        <Button
          variant="outline"
          size="icon"
          aria-label="Open navigation menu"
          className="lg:hidden"
          onClick={onOpenMobileNav}
        >
          <Menu className="size-4" />
        </Button>

        {/* Industry selector (strictly implemented verticals) */}
        <div className="flex items-center gap-1.5">
          <span className="hidden text-[11px] font-medium text-[#475569] sm:inline">
            Industry
          </span>
          <Select value={industryId} onValueChange={setIndustryId}>
            <SelectTrigger
              size="sm"
              aria-label="Select industry vertical"
              className="min-w-[140px] sm:min-w-[175px]"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {industryOptions.map((item) => (
                <SelectItem key={item.industry_id} value={item.industry_id}>
                  {item.industry_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {/* Reporting Period selector */}
        <div className="flex items-center gap-1.5">
          <span className="hidden text-[11px] font-medium text-[#475569] sm:inline">
            Period
          </span>
          <Select value={periodId} onValueChange={setPeriodId}>
            <SelectTrigger
              size="sm"
              aria-label="Select reporting period"
              className="min-w-[130px] font-mono tabular-nums"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {periodOptions.map((p) => (
                <SelectItem key={p.period_id} value={p.period_id}>
                  <span className="font-mono tabular-nums">
                    {formatPeriodShort(p.period_id, p.fiscal_period_code)} ·{" "}
                    {p.period_id}
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {/* Default Scope Group selector */}
        <div className="flex items-center gap-1.5">
          <span className="hidden text-[11px] font-medium text-[#475569] md:inline">
            Scope
          </span>
          <Select value={scopeGroup} onValueChange={setScopeGroup}>
            <SelectTrigger
              size="sm"
              aria-label="Select default reporting scope group"
              className="min-w-[155px] sm:min-w-[185px]"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {scopeOptions.map((scope) => (
                <SelectItem key={scope.scope_group} value={scope.scope_group}>
                  <span className="flex items-center gap-2">
                    <span>{scope.label}</span>
                    {!scope.peerComparable ? (
                      <span className="rounded bg-amber-50 px-1 py-0.2 text-[10px] font-medium text-amber-800">
                        Isolated
                      </span>
                    ) : null}
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Right side: Operating mode & API health / dataset freshness pill */}
      <div className="flex items-center gap-2">
        {apiHealthy && datasetMeta ? (
          <Badge
            variant={
              datasetMeta.is_synthetic_demo
                ? "warning"
                : datasetMeta.deployment_mode === "public"
                  ? "primary"
                  : "outline"
            }
            className="hidden cursor-default px-2 py-0.5 font-mono text-[10px] sm:inline-flex"
            title={
              datasetMeta.public_warning ??
              `Mode: ${datasetMeta.deployment_mode ?? "local"} | Origin: ${datasetMeta.data_origin ?? "local_research"} | RAG: ${health?.rag_retrieval_mode ?? "auto"}`
            }
          >
            {datasetMeta.is_synthetic_demo
              ? "Synthetic Demo"
              : datasetMeta.deployment_mode === "public"
                ? "Public Demo"
                : "Local Research"}
          </Badge>
        ) : null}
        <Tooltip>
          <TooltipTrigger asChild>
            <Badge
              variant={
                apiHealthy
                  ? "success"
                  : healthError
                    ? "destructive"
                    : "secondary"
              }
              className="cursor-default gap-1.5 px-2 py-1 font-mono text-[11px]"
            >
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  apiHealthy
                    ? "bg-emerald-600"
                    : healthError
                      ? "bg-rose-600"
                      : "bg-slate-400",
                )}
              />
              <span>
                {apiHealthy
                  ? "API Live"
                  : healthLoading
                    ? "Connecting"
                    : "API Offline"}
              </span>
              {health?.dataset_version ? (
                <span className="hidden text-emerald-700/80 sm:inline">
                  · {health.dataset_version.slice(0, 8)}
                </span>
              ) : null}
            </Badge>
          </TooltipTrigger>
          <TooltipContent align="end">
            {apiHealthy ? (
              <div className="space-y-1">
                <div className="font-semibold text-white">
                  Read-Only DuckDB Ready
                </div>
                <div className="font-mono text-[10px] text-slate-300">
                  Mode: {datasetMeta?.deployment_mode ?? health?.deployment_mode ?? "local"} ·{" "}
                  Origin: {datasetMeta?.data_origin ?? "local_research"}
                </div>
                <div className="font-mono text-[10px] text-slate-300">
                  Version: {health?.dataset_version ?? "—"}
                </div>
                <div className="text-[10px] text-slate-300">
                  DB modified:{" "}
                  {formatDate(datasetMeta?.db_modified_at ?? null)}
                </div>
                {datasetMeta?.period_span ? (
                  <div className="text-[10px] text-slate-300">
                    Span: {datasetMeta.period_span.min_period_id ?? "—"} to{" "}
                    {datasetMeta.period_span.max_period_id ?? "—"} (
                    {datasetMeta.period_span.period_count} quarters)
                  </div>
                ) : null}
              </div>
            ) : (
              <div>
                {healthError
                  ? "Unable to reach Quantour FastAPI backend. Free-tier hosted instances can take ~30–60s to wake on first request, or Overview will load the synthetic fallback preview."
                  : "Checking FastAPI readiness (free-tier instances may take ~30–60s on cold start)..."}
              </div>
            )}
          </TooltipContent>
        </Tooltip>
      </div>
    </header>
  );
}
