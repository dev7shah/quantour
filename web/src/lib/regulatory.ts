"use client";

import { apiFetch } from "@/lib/api/client";

export interface RegulatoryOverviewResponse {
  coverage: {
    storage_ready: boolean;
    db_path: string;
    counts: {
      series_registered: number;
      observations_total: number;
      observations_valid: number;
      observations_quarantined: number;
      policy_events: number;
      documents: number;
      revisions: number;
    };
    by_category: Array<{
      category: string;
      observations: number;
      series_count: number;
      valid_count: number;
      quarantined_count: number;
      earliest_date?: string | null;
      latest_date?: string | null;
      latest_publication_date?: string | null;
    }>;
  };
  freshness: Array<{
    category: string;
    provider_id: string;
    display_name: string;
    latest_observation_date?: string | null;
    latest_publication_date?: string | null;
    expected_publication_frequency: string;
    observed_lag_days?: number | null;
    observation_count: number;
    valid_count: number;
    quarantined_count: number;
    freshness_state: string;
    note: string;
  }>;
  provider_health: Array<{
    provider_id: string;
    display_name: string;
    official_source: string;
    status: string;
    acquisition_methods: string[];
    supported_categories: string[];
    limitations: string;
  }>;
  headlines: Record<string, unknown>;
}

export interface FxAnalyticsResponse {
  series_id: string;
  display_name: string;
  canonical_unit: string;
  source_attribution: string;
  direction_note: string;
  latest: {
    date?: string;
    rate?: number;
    daily_change_pct?: number | null;
    weekly_change_pct?: number | null;
    monthly_change_pct?: number | null;
    quarterly_change_pct?: number | null;
    ytd_change_pct?: number | null;
    rolling_20d_avg?: number | null;
    rolling_60d_avg?: number | null;
    annualized_volatility_pct?: number | null;
    period_min?: number | null;
    period_max?: number | null;
    observation_count?: number;
  };
  series: Array<{ date: string; value: number }>;
  normalized_comparison: Record<string, Array<{ date: string; rate: number; indexed_100: number }>>;
  mpc_event_windows: Array<{
    event_date: string;
    title: string;
    pre_rate: number;
    t0_rate: number;
    t5_rate: number;
    t0_change_pct: number | null;
    t5_change_pct: number | null;
  }>;
  benchmark_correlation: {
    available: boolean;
    benchmark?: string;
    overlap_sessions?: number;
    daily_return_correlation?: number | null;
    note: string;
  };
}

export interface PolicyAnalyticsResponse {
  latest_rates: Record<
    string,
    {
      value: number;
      effective_date: string;
      previous_value?: number | null;
      last_change_bps?: number | null;
      days_since_effective: number;
    }
  >;
  corridor: {
    repo_rate?: number | null;
    sdf_floor_rate?: number | null;
    msf_ceiling_rate?: number | null;
    corridor_width_bps?: number | null;
  };
  rate_history: Record<string, Array<{ date: string; value: number }>>;
  events: Array<{
    event_id: string;
    event_type: string;
    policy_instrument: string;
    announcement_date: string;
    effective_date: string;
    previous_rate?: number | null;
    new_rate?: number | null;
    change_bps?: number | null;
    title: string;
    source_url: string;
  }>;
  covered_bank_nims: Array<{
    company_id: string;
    period_id: string;
    period_end_date: string;
    canonical_value: number;
    yoy_pct?: number | null;
  }>;
  comparability_note: string;
}

export interface LiquidityAnalyticsResponse {
  headline_liquidity: {
    as_of_date?: string;
    latest_net_liquidity_cr?: number;
    regime_label?: string;
    sign_convention?: string;
    rolling_14d_avg_cr?: number;
    surplus_observations?: number;
    deficit_observations?: number;
  };
  durable_liquidity: {
    as_of_date?: string;
    net_durable_liquidity_cr?: number;
    regime_label?: string;
    sign_convention?: string;
  };
  money_market_spreads: {
    policy_repo_rate_pct?: number | null;
    wacr_pct?: number | null;
    treps_pct?: number | null;
    market_repo_pct?: number | null;
    wacr_minus_repo_bps?: number | null;
    treps_minus_repo_bps?: number | null;
    market_repo_minus_repo_bps?: number | null;
  };
  series: Record<string, Array<{ date: string; value: number }>>;
  note: string;
}

export interface YieldAnalyticsResponse {
  yield_curve_sgl: Array<{
    series_id: string;
    label: string;
    maturity_years: number;
    yield_pct: number | null;
    as_of_date: string | null;
    reporting_scope: string;
    missing_note?: string;
  }>;
  latest_benchmarks: {
    gsec_10y_par_yield_fbil?: { value: number; date: string } | null;
    gsec_10y_sgl_yield?: { value: number; date: string } | null;
    tbill_91d_auction_cutoff?: { value: number; date: string } | null;
    spread_10y_minus_91d_bps?: number | null;
    spread_10y_par_minus_repo_bps?: number | null;
  };
  histories: Record<string, Array<{ date: string; value: number }>>;
  par_10y_history: Array<{ date: string; value: number }>;
  methodology_note: string;
}

export interface BankingSystemResponse {
  latest: Record<
    string,
    { value: number; date: string; yoy_growth_pct?: number | null; unit: string }
  >;
  deposit_mix?: { demand_share_pct: number; time_share_pct: number } | null;
  covered_banks_vs_system: Array<{
    company_id: string;
    period_id: string | null;
    period_end_date: string | null;
    standalone_deposits_cr: number | null;
    standalone_yoy_deposits_pct: number | null;
    approx_share_of_scb_deposits_pct: number | null;
    standalone_advances_cr: number | null;
    approx_ratio_to_scb_credit_pct: number | null;
    standalone_cd_ratio_pct: number | null;
  }>;
  covered_3bank_summary: {
    combined_standalone_deposits_cr: number;
    combined_standalone_advances_cr: number;
    accounting_compatibility_note: string;
  };
  histories: Record<string, Array<{ date: string; value: number }>>;
}

export interface SectoralCreditResponse {
  as_of_date: string | null;
  non_food_credit_cr: number | null;
  categories: Array<{
    series_id: string;
    display_name: string;
    hierarchy_parent_id: string | null;
    hierarchy_level: number;
    is_rollup_parent: boolean;
    observation_date: string;
    value_cr: number;
    share_of_non_food_credit_pct: number | null;
    yoy_growth_pct: number | null;
  }>;
  histories: Record<string, Array<{ date: string; value: number }>>;
  hierarchy_warning: string;
}

export interface TelecomRegulatoryResponse {
  national: Record<
    string,
    {
      value: number;
      date: string;
      period_id: string;
      unit: string;
      methodology_version: string;
      mom_net_add?: number | null;
      mom_pct?: number | null;
      yoy_pct?: number | null;
    }
  >;
  operators: Array<{
    operator_id: string;
    period_id: string;
    wireless_mobile_subs_mn: number | null;
    mom_net_add_mn: number | null;
    yoy_growth_pct: number | null;
    market_share_pct: number | null;
    mom_share_change_pp: number | null;
    active_vlr_pct: number | null;
    revision_status: string;
    quarantine_reason?: string | null;
  }>;
  market_concentration: {
    hhi_index: number | null;
    covered_share_sum_pct: number;
    note: string;
  };
  histories: Record<string, Array<{ date: string; period_id: string; value: number; methodology_version: string }>>;
  operator_share_history: Record<
    string,
    Array<{ date: string; period_id: string; value: number; revision_status: string }>
  >;
  methodology_breaks: Array<{ effective_period: string; title: string; detail: string }>;
  scope_guardrail: string;
}

export function fetchRegulatoryOverview(as_of_date?: string): Promise<RegulatoryOverviewResponse> {
  return apiFetch("/api/v1/regulatory/overview", { params: as_of_date ? { as_of_date } : undefined });
}

export function fetchMacroFx(series_id = "fx_usd_inr_ref"): Promise<FxAnalyticsResponse> {
  return apiFetch("/api/v1/macro/fx", { params: { series_id } });
}

export function fetchMacroPolicy(): Promise<PolicyAnalyticsResponse> {
  return apiFetch("/api/v1/macro/policy");
}

export function fetchMacroLiquidity(): Promise<LiquidityAnalyticsResponse> {
  return apiFetch("/api/v1/macro/liquidity");
}

export function fetchMacroYields(): Promise<YieldAnalyticsResponse> {
  return apiFetch("/api/v1/macro/yields");
}

export function fetchMacroContext(): Promise<{
  monetary_and_reserves: {
    latest: Record<string, { value: number; date: string; unit: string; yoy_growth_pct?: number | null }>;
    fx_reserves_composition_pct: Record<string, number>;
    histories: Record<string, Array<{ date: string; value: number }>>;
    note: string;
  };
  macro_indicators: Record<
    string,
    {
      value: number;
      date: string;
      unit: string;
      methodology_version: string;
      source_institution: string;
      yoy_pct?: number | null;
    }
  >;
}> {
  return apiFetch("/api/v1/macro/context");
}

export function fetchBankingSystem(): Promise<BankingSystemResponse> {
  return apiFetch("/api/v1/banking/system");
}

export function fetchSectoralCredit(): Promise<SectoralCreditResponse> {
  return apiFetch("/api/v1/banking/sectoral-credit");
}

export function fetchTelecomRegulatory(): Promise<TelecomRegulatoryResponse> {
  return apiFetch("/api/v1/telecom/regulatory");
}

export function searchRegulatoryDocs(q: string): Promise<{
  query: string;
  mode: string;
  index_ready: boolean;
  total_indexed_chunks?: number;
  hits: Array<{
    chunk_id: string;
    document_id: string;
    title: string;
    institution: string;
    document_type: string;
    period_id: string;
    publication_date?: string | null;
    page_number?: number | null;
    source_url?: string | null;
    score: number;
    excerpt: string;
  }>;
}> {
  return apiFetch("/api/v1/regulatory/documents/search", { params: { q, top_k: 8 } });
}

export function fetchRegulatoryReportsList(): Promise<{
  reports: Array<{ report_type: string; title: string; description: string }>;
}> {
  return apiFetch("/api/v1/regulatory/reports");
}

export function generateRegulatoryReportApi(report_type: string): Promise<{
  report_type: string;
  title: string;
  generated_at_utc: string;
  markdown: string;
  limitations: string[];
}> {
  return apiFetch(`/api/v1/regulatory/reports/${encodeURIComponent(report_type)}`);
}

export function triggerLocalRegulatorySync(body: {
  categories?: string[];
  mode?: "incremental" | "backfill";
}): Promise<Record<string, unknown>> {
  return apiFetch("/api/v1/local/regulatory/sync", {
    init: {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "Content-Type": "application/json" },
    },
  });
}
