"use client";

import { useEffect, useMemo, useState } from "react";
import { usePathname } from "next/navigation";
import { Menu, Search } from "lucide-react";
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
    "trai_regulatory_mobile",
    "trai_regulatory_rural_wireless",
  ],
  banking: [
    "banking_standalone",
    "banking_consolidated",
    "hdfc_non_annualised_roa",
  ],
};

interface TopBarProps {
  onOpenMobileNav?: () => void;
  onOpenGlobalSearch?: () => void;
}

export function TopBar({ onOpenMobileNav, onOpenGlobalSearch }: TopBarProps) {
  const pathname = usePathname();
  const marketWatch = pathname === "/markets" || pathname === "/corporate" || pathname === "/operations";
  const {
    industryId,
    periodId,
    scopeGroup,
    setIndustryId,
    setPeriodId,
    setScopeGroup,
  } = useGlobalFilters();

  const { data: health, isError: healthError } = useHealth();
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
        peerComparable: meta?.peerComparable ?? true,
      };
    });
  }, [scopesData, industryId, scopeGroup]);

  const connected = Boolean(health?.status === "ok" && health.database_ready);
  const synthetic = Boolean(health?.is_synthetic_demo || datasetMeta?.is_synthetic_demo);
  const filterClass = "h-8 w-full min-w-0 rounded-[5px] border-[#dbe2ec] bg-white px-2 text-xs shadow-none sm:px-2.5 [&_[data-filter-detail]]:hidden";

  return (
    <header
      data-slot="topbar"
      className="no-print relative z-30 border-b border-[#dce3ed] bg-white px-4 py-2.5 sm:px-6 lg:sticky lg:top-0 lg:flex lg:min-h-[65px] lg:items-center lg:justify-between lg:gap-4 lg:px-7"
    >
      <div className="mb-2 flex h-9 items-center gap-2.5 lg:hidden">
        <Button variant="outline" size="icon" aria-label="Open navigation menu" className="size-8" onClick={onOpenMobileNav}>
          <Menu className="size-4" />
        </Button>
        <span className="text-base font-semibold tracking-tight">Quantour</span>
      </div>

      {!marketWatch && <div role="group" aria-label="Market filters" className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.3fr)] gap-2 sm:flex sm:flex-wrap sm:items-center sm:gap-4">
        <div className="min-w-0 sm:flex sm:items-center sm:gap-2">
          <span className="block pb-0.5 text-[10px] font-medium text-slate-500 sm:pb-0 sm:text-xs">Industry</span>
          <Select value={industryId} onValueChange={setIndustryId}>
            <SelectTrigger size="sm" aria-label="Select industry vertical" className={filterClass + " sm:w-[116px]"}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {industryOptions.map((item) => (
                <SelectItem key={item.industry_id} value={item.industry_id}>
                  {item.industry_id === "banking" ? "Banking" : item.industry_id === "telecom" ? "Telecom" : item.industry_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="min-w-0 sm:flex sm:items-center sm:gap-2">
          <span className="block pb-0.5 text-[10px] font-medium text-slate-500 sm:pb-0 sm:text-xs">Quarter</span>
          <Select value={periodId} onValueChange={setPeriodId}>
            <SelectTrigger size="sm" aria-label="Select reporting period" className={filterClass + " tabular-nums sm:w-[113px]"}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {periodOptions.map((period) => (
                <SelectItem key={period.period_id} value={period.period_id}>
                  {formatPeriodShort(period.period_id, period.fiscal_period_code)}
                  <span data-filter-detail=""> · {period.period_id}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="min-w-0 sm:flex sm:items-center sm:gap-2">
          <span className="block pb-0.5 text-[10px] font-medium text-slate-500 sm:pb-0 sm:text-xs">Scope</span>
          <Select value={scopeGroup} onValueChange={setScopeGroup}>
            <SelectTrigger size="sm" aria-label="Select default reporting scope group" className={filterClass + " sm:w-[153px]"}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {scopeOptions.map((scope) => (
                <SelectItem key={scope.scope_group} value={scope.scope_group}>
                  {scope.label}
                  {!scope.peerComparable && <span data-filter-detail="" className="ml-2 text-[10px] text-amber-800">Isolated</span>}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>}

      <div className="absolute top-5 right-4 flex items-center gap-2.5 sm:right-6 lg:static lg:ml-auto">
        {onOpenGlobalSearch && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onOpenGlobalSearch}
            aria-label="Open global search"
            data-testid="topbar-global-search-btn"
            className="h-8 gap-1.5 rounded-[5px] border-[#dbe2ec] bg-white px-2.5 text-xs font-medium text-slate-600 shadow-none hover:bg-slate-50"
          >
            <Search className="size-3.5" />
            <span className="hidden sm:inline">Search</span>
            <kbd className="hidden rounded border border-slate-200 bg-slate-50 px-1 font-mono text-[10px] text-slate-500 xl:inline">
              ⌘K
            </kbd>
          </Button>
        )}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              className="inline-flex items-center gap-1.5 rounded text-[11px] font-medium whitespace-nowrap text-slate-600"
            >
              <span aria-hidden="true" className={cn(
                "size-1.5 rounded-full",
                synthetic ? "bg-amber-600" : connected ? "bg-emerald-600" : healthError ? "bg-rose-500" : "bg-slate-400",
              )} />
              {synthetic ? "Synthetic demo" : connected ? (marketWatch ? "Warehouse connected" : "Data connected") : healthError ? "Data offline" : "Connecting"}
            </button>
          </TooltipTrigger>
          <TooltipContent align="end">
            {connected ? (
              <div className="space-y-1">
                <div>{synthetic ? "Figures are illustrative." : "Historical financial data from reporting periods."}</div>
                {datasetMeta?.db_modified_at && <div>Snapshot updated {formatDate(datasetMeta.db_modified_at)}</div>}
                {datasetMeta?.counts && <div>{datasetMeta.counts.observations_valid} of {datasetMeta.counts.observations_total} observations valid</div>}
                {health?.dataset_version && <div>Dataset {health.dataset_version.slice(0, 10)}</div>}
              </div>
            ) : (
              <div>{healthError ? "Data service unavailable. Check the overview for a saved preview." : "Connecting to the financial data service."}</div>
            )}
          </TooltipContent>
        </Tooltip>
      </div>
    </header>
  );
}
