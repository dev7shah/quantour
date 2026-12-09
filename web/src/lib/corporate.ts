"use client";

import { apiFetch } from "@/lib/api/client";

export interface CorporateEntitySummary {
  entity_id: string;
  company_id: string;
  fundamental_company_id?: string | null;
  legal_name: string;
  display_name: string;
  entity_kind: string;
  nse_symbol?: string | null;
  bse_code?: string | null;
  isin?: string | null;
  cin?: string | null;
  sec_cik?: string | null;
  industry: string;
  accounting_standard: string;
  available_scopes: string[];
  listing_status: string;
  market_symbol?: string | null;
  ir_website?: string | null;
  counts: {
    announcements: number;
    events: number;
    actions: number;
    earnings_releases: number;
  };
  latest_publication_utc?: string | null;
  market_quote?: {
    symbol: string;
    price: number;
    change_pct?: number | null;
    as_of_utc?: string | null;
    freshness_state: string;
  } | null;
}

export interface CorporateEventItem {
  event_id: string;
  entity_id: string;
  company_id: string;
  instrument_id?: string | null;
  event_type: string;
  primary_category: string;
  categories: string[];
  materiality: string;
  canonical_title: string;
  publication_timestamp_utc: string;
  publication_timestamp_exchange: string;
  event_date?: string | null;
  reporting_period?: string | null;
  reporting_scope?: string | null;
  reconciliation_confidence: number;
  review_status: string;
  source_count: number;
  providers: string[];
  dedup_match_reason: string;
  primary_source_url?: string | null;
  attachment_count: number;
}

export interface CorporateEventsResponse {
  total: number;
  limit: number;
  offset: number;
  items: CorporateEventItem[];
}

export interface CorporateEventDetailResponse {
  event: CorporateEventItem;
  sources: Array<{
    announcement_id: string;
    provider: string;
    exchange: string;
    original_title: string;
    original_category: string;
    normalized_category: string;
    publication_timestamp_exchange: string;
    source_url?: string | null;
    original_description?: string | null;
    materiality: string;
  }>;
  documents: CorporateDocumentItem[];
  market_reaction?: EventReactionItem | null;
}

export interface CorporateActionItem {
  action_id: string;
  entity_id: string;
  company_id: string;
  action_type: string;
  original_description: string;
  ex_date?: string | null;
  record_date?: string | null;
  effective_date?: string | null;
  payment_date?: string | null;
  dividend_amount?: number | null;
  dividend_currency?: string | null;
  split_numerator?: number | null;
  split_denominator?: number | null;
  bonus_ratio?: string | null;
  rights_ratio?: string | null;
  primary_provider: string;
  confirmation_status: string;
  validation_status: string;
  validation_notes: string[];
}

export interface CorporateActionAnalyticsResponse {
  entity_id: string;
  total_actions: number;
  dividend_count: number;
  trailing_12m_dps?: number | null;
  dividend_currency?: string | null;
  dividend_frequency: string;
  latest_dividend?: {
    ex_date?: string | null;
    amount: number;
    action_type: string;
    description: string;
  } | null;
  trailing_dividend_yield_pct?: number | null;
  reference_price?: number | null;
  reference_price_as_of?: string | null;
  yield_note: string;
  dividend_timeline: Array<{
    action_id: string;
    ex_date?: string | null;
    record_date?: string | null;
    action_type: string;
    dividend_amount: number;
    currency: string;
    description: string;
    provider: string;
    validation_status: string;
  }>;
  splits_and_bonuses: Array<Record<string, unknown>>;
  other_actions: Array<Record<string, unknown>>;
}

export interface CorporateCalendarResponse {
  total: number;
  upcoming_count: number;
  confirmed_count: number;
  tentative_count: number;
  methodology_note: string;
  items: Array<{
    calendar_event_id: string;
    entity_id: string;
    event_type: string;
    title: string;
    scheduled_date: string;
    effective_status: string;
    confirmation_status: string;
    announcement_source: string;
    source_url?: string | null;
    status_note?: string | null;
    reporting_period?: string | null;
    is_upcoming: boolean;
  }>;
}

export interface EventReactionItem {
  event_id: string;
  entity_id: string;
  symbol?: string | null;
  benchmark_symbol: string;
  primary_category: string;
  materiality: string;
  canonical_title: string;
  published_local_iso: string;
  session_timing: string;
  effective_session_date: string;
  data_available: boolean;
  prev_close?: number | null;
  t0_close?: number | null;
  t0_return_pct?: number | null;
  t1_return_pct?: number | null;
  t3_return_pct?: number | null;
  t5_return_pct?: number | null;
  t10_return_pct?: number | null;
  relative_volume_t0?: number | null;
  benchmark_t0_return_pct?: number | null;
  benchmark_t5_return_pct?: number | null;
  excess_t0_return_pct?: number | null;
  excess_t5_return_pct?: number | null;
  attribution_note: string;
}

export interface CorporateMarketReactionsResponse {
  entity_id: string;
  display_name: string;
  market_symbol?: string | null;
  benchmark_symbol: string;
  total_events_matched: number;
  evaluated_count: number;
  events_with_market_data: number;
  avg_abs_t0_move_pct?: number | null;
  attribution_note: string;
  reactions: EventReactionItem[];
  chart_markers: Array<{
    event_id: string;
    time: string;
    category: string;
    materiality: string;
    title: string;
    t0_return_pct?: number | null;
    excess_t5_return_pct?: number | null;
    relative_volume_t0?: number | null;
  }>;
}

export interface CorporateDocumentItem {
  document_id: string;
  entity_id: string;
  company_id: string;
  provider: string;
  document_type: string;
  file_format: string;
  title: string;
  source_url?: string | null;
  local_path?: string | null;
  sha256?: string | null;
  file_size_bytes?: number | null;
  page_count?: number | null;
  has_page_numbers: boolean;
  publication_date?: string | null;
  reporting_period?: string | null;
  reporting_scope?: string | null;
  lifecycle_status: string;
  chunk_count: number;
}

export interface CorporateDocumentSearchResponse {
  query: string;
  entity_id?: string | null;
  citation_count: number;
  citations: Array<{
    citation_id: string;
    chunk_id: string;
    source_id: string;
    source_index: string;
    entity_id: string;
    company_name: string;
    title: string;
    document_type: string;
    reporting_period: string;
    reporting_scope: string;
    section_heading: string;
    page_numbers: number[];
    has_page_numbers: boolean;
    score: number;
    document_url?: string | null;
    excerpt: string;
  }>;
}

export interface CorporateProvidersStatusResponse {
  providers: Array<{
    provider_id: string;
    status: string;
    http_status?: number | null;
    checked_at_utc: string;
    message: string;
    capabilities: Record<string, string>;
  }>;
  coverage: {
    storage_ready: boolean;
    counts: Record<string, number>;
    by_entity: Array<Record<string, unknown>>;
    by_provider: Array<Record<string, unknown>>;
    recent_runs: Array<Record<string, unknown>>;
  };
}

export function fetchCorporateEntities(industry?: string): Promise<{ total: number; items: CorporateEntitySummary[] }> {
  return apiFetch("/api/v1/corporate/entities", { params: industry ? { industry } : undefined });
}

export function fetchCorporateEntityProfile(entityId: string): Promise<Record<string, unknown>> {
  return apiFetch(`/api/v1/corporate/entities/${encodeURIComponent(entityId)}`);
}

export function fetchCorporateEvents(params: {
  entity_id?: string;
  category?: string;
  materiality?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<CorporateEventsResponse> {
  return apiFetch("/api/v1/corporate/events", { params });
}

export function fetchCorporateEventDetail(eventId: string): Promise<CorporateEventDetailResponse> {
  return apiFetch(`/api/v1/corporate/events/${encodeURIComponent(eventId)}`);
}

export function fetchCorporateCalendar(params: {
  entity_id?: string;
  upcoming_only?: boolean;
  limit?: number;
}): Promise<CorporateCalendarResponse> {
  return apiFetch("/api/v1/corporate/earnings-calendar", { params });
}

export function fetchCorporateReleases(params: {
  entity_id?: string;
  reporting_scope?: string;
  limit?: number;
}): Promise<{ total: number; items: Array<Record<string, unknown>> }> {
  return apiFetch("/api/v1/corporate/earnings-releases", { params });
}

export function fetchCorporateDigest(entityId: string, reporting_scope?: string): Promise<Record<string, unknown>> {
  return apiFetch(`/api/v1/corporate/earnings-digest/${encodeURIComponent(entityId)}`, {
    params: reporting_scope ? { reporting_scope } : undefined,
  });
}

export function fetchCorporateActions(params: {
  entity_id?: string;
  action_type?: string;
  upcoming_only?: boolean;
  limit?: number;
}): Promise<{ total: number; items: CorporateActionItem[] }> {
  return apiFetch("/api/v1/corporate/actions", { params });
}

export function fetchCorporateActionAnalytics(entityId: string): Promise<CorporateActionAnalyticsResponse> {
  return apiFetch(`/api/v1/corporate/actions/${encodeURIComponent(entityId)}/analytics`);
}

export function fetchCorporateMarketReactions(
  entityId: string,
  params?: { category?: string; materiality?: string; limit?: number },
): Promise<CorporateMarketReactionsResponse> {
  return apiFetch(`/api/v1/corporate/market-reactions/${encodeURIComponent(entityId)}`, { params });
}

export function fetchCorporateDocuments(params: {
  entity_id?: string;
  lifecycle_status?: string;
  limit?: number;
}): Promise<{ total: number; items: CorporateDocumentItem[] }> {
  return apiFetch("/api/v1/corporate/documents", { params });
}

export function searchCorporateDocuments(
  q: string,
  entity_id?: string,
  top_k = 6,
): Promise<CorporateDocumentSearchResponse> {
  return apiFetch("/api/v1/corporate/documents/search", {
    params: { q, entity_id, top_k },
  });
}

export function fetchCorporateProvidersStatus(live_probe = false): Promise<CorporateProvidersStatusResponse> {
  return apiFetch("/api/v1/corporate/providers/status", { params: { live_probe } });
}

export function fetchCorporateReportTemplates(): Promise<{
  total: number;
  templates: Array<{ report_type: string; title: string; description: string; requires_entity: boolean }>;
}> {
  return apiFetch("/api/v1/corporate/reports/templates");
}

export function generateCorporateReport(params: {
  report_type: string;
  entity_id?: string;
  reporting_scope?: string;
  limit?: number;
}): Promise<Record<string, unknown>> {
  return apiFetch("/api/v1/corporate/reports/generate", {
    params,
    init: { method: "POST" },
  });
}

export function syncLocalCorporateEntity(body: {
  entity_id: string;
  lookback_days?: number;
}): Promise<Record<string, unknown>> {
  return apiFetch("/api/v1/local/corporate/sync", {
    init: {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "Content-Type": "application/json" },
    },
  });
}

export function importLocalBseRows(body: {
  kind: "announcements" | "actions";
  default_entity_id?: string;
  rows: Array<Record<string, unknown>>;
}): Promise<Record<string, unknown>> {
  return apiFetch("/api/v1/local/corporate/import-bse", {
    init: {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "Content-Type": "application/json" },
    },
  });
}

export function processLocalCorporateDocuments(body: {
  entity_id?: string;
  limit?: number;
}): Promise<Record<string, unknown>> {
  return apiFetch("/api/v1/local/corporate/process-documents", {
    init: {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "Content-Type": "application/json" },
    },
  });
}
