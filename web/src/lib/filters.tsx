"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  type ReactNode,
} from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  DEFAULT_INDUSTRY_ID,
  DEFAULT_PERIOD_ID,
  getDefaultScopeForIndustry,
} from "@/lib/constants";

export interface GlobalFilterState {
  industryId: string;
  periodId: string;
  scopeGroup: string;
}

export interface GlobalFilterContextValue extends GlobalFilterState {
  setIndustryId: (industryId: string) => void;
  setPeriodId: (periodId: string) => void;
  setScopeGroup: (scopeGroup: string) => void;
  setFilters: (patch: Partial<GlobalFilterState>) => void;
  resetFilters: () => void;
  buildHref: (
    targetPathname: string,
    extraParams?: Record<string, string | null | undefined>,
  ) => string;
}

const GlobalFilterContext = createContext<GlobalFilterContextValue | null>(
  null,
);

const PARAM_INDUSTRY = "industry";
const PARAM_PERIOD = "period";
const PARAM_SCOPE = "scope";

export function FilterProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const industryId = searchParams.get(PARAM_INDUSTRY) || DEFAULT_INDUSTRY_ID;
  const defaultScopeForIndustry = getDefaultScopeForIndustry(industryId);
  const periodId = searchParams.get(PARAM_PERIOD) || DEFAULT_PERIOD_ID;
  const scopeGroup = searchParams.get(PARAM_SCOPE) || defaultScopeForIndustry;

  const setFilters = useCallback(
    (patch: Partial<GlobalFilterState>) => {
      const nextParams = new URLSearchParams(searchParams.toString());
      let effectiveIndustry = industryId;

      if (patch.industryId !== undefined) {
        const val = patch.industryId.trim();
        effectiveIndustry = val || DEFAULT_INDUSTRY_ID;
        if (!val || val === DEFAULT_INDUSTRY_ID) {
          nextParams.delete(PARAM_INDUSTRY);
        } else {
          nextParams.set(PARAM_INDUSTRY, val);
        }
        if (effectiveIndustry !== industryId) {
          // Reset industry-specific scope and URL company/metric selections cleanly on vertical switch.
          nextParams.delete(PARAM_SCOPE);
          nextParams.delete("company");
          nextParams.delete("metric");
        }
      }

      if (patch.periodId !== undefined) {
        const val = patch.periodId.trim();
        if (!val || val === DEFAULT_PERIOD_ID) {
          nextParams.delete(PARAM_PERIOD);
        } else {
          nextParams.set(PARAM_PERIOD, val);
        }
      }

      if (patch.scopeGroup !== undefined) {
        const val = patch.scopeGroup.trim();
        const targetDefaultScope = getDefaultScopeForIndustry(effectiveIndustry);
        if (!val || val === targetDefaultScope) {
          nextParams.delete(PARAM_SCOPE);
        } else {
          nextParams.set(PARAM_SCOPE, val);
        }
      }

      const qs = nextParams.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [industryId, pathname, router, searchParams],
  );

  const setIndustryId = useCallback(
    (nextIndustryId: string) => setFilters({ industryId: nextIndustryId }),
    [setFilters],
  );

  const setPeriodId = useCallback(
    (nextPeriodId: string) => setFilters({ periodId: nextPeriodId }),
    [setFilters],
  );

  const setScopeGroup = useCallback(
    (nextScopeGroup: string) => setFilters({ scopeGroup: nextScopeGroup }),
    [setFilters],
  );

  const resetFilters = useCallback(() => {
    const nextParams = new URLSearchParams(searchParams.toString());
    nextParams.delete(PARAM_INDUSTRY);
    nextParams.delete(PARAM_PERIOD);
    nextParams.delete(PARAM_SCOPE);
    const qs = nextParams.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [pathname, router, searchParams]);

  const buildHref = useCallback(
    (
      targetPathname: string,
      extraParams?: Record<string, string | null | undefined>,
    ): string => {
      const nextParams = new URLSearchParams();
      if (industryId !== DEFAULT_INDUSTRY_ID) {
        nextParams.set(PARAM_INDUSTRY, industryId);
      }
      if (periodId !== DEFAULT_PERIOD_ID) {
        nextParams.set(PARAM_PERIOD, periodId);
      }
      if (scopeGroup !== defaultScopeForIndustry) {
        nextParams.set(PARAM_SCOPE, scopeGroup);
      }
      if (extraParams) {
        for (const [k, v] of Object.entries(extraParams)) {
          if (v !== undefined && v !== null && v !== "") {
            nextParams.set(k, v);
          }
        }
      }
      const qs = nextParams.toString();
      return qs ? `${targetPathname}?${qs}` : targetPathname;
    },
    [defaultScopeForIndustry, industryId, periodId, scopeGroup],
  );

  const value = useMemo<GlobalFilterContextValue>(
    () => ({
      industryId,
      periodId,
      scopeGroup,
      setIndustryId,
      setPeriodId,
      setScopeGroup,
      setFilters,
      resetFilters,
      buildHref,
    }),
    [
      industryId,
      periodId,
      scopeGroup,
      setIndustryId,
      setPeriodId,
      setScopeGroup,
      setFilters,
      resetFilters,
      buildHref,
    ],
  );

  return (
    <GlobalFilterContext.Provider value={value}>
      {children}
    </GlobalFilterContext.Provider>
  );
}

export function useGlobalFilters(): GlobalFilterContextValue {
  const ctx = useContext(GlobalFilterContext);
  if (!ctx) {
    throw new Error("useGlobalFilters must be used inside <FilterProvider>.");
  }
  return ctx;
}
