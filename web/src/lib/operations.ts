"use client";

import { apiFetch } from "@/lib/api/client";

export interface SystemCapabilitiesResponse {
  deployment_mode: string;
  deployment_policy: string;
  environment: string;
  local_market_enabled: boolean;
  local_corporate_enabled: boolean;
  local_regulatory_enabled: boolean;
  local_ops_enabled: boolean;
  byok_supported: boolean;
  llm_provider: string;
  llm_enabled: boolean;
  rag_retrieval_mode: string;
}

export interface DisambiguationNotice {
  topic: string;
  message: string;
  candidates?: string[];
}

export interface UnifiedSearchResponse {
  query: string;
  total_matches: number;
  disambiguations: DisambiguationNotice[];
  results: {
    companies_and_entities: Array<{
      id: string;
      name: string;
      legal_name?: string | null;
      industry_id?: string | null;
      symbol?: string | null;
      entity_kind?: string | null;
      source_domain: string;
    }>;
    instruments: Array<{
      symbol: string;
      display_name: string;
      asset_class?: string;
      exchange?: string;
    }>;
    metrics: Array<{
      metric_id: string;
      display_name: string;
      category?: string;
      industry_id: string;
      canonical_unit: string;
    }>;
    regulatory_series: Array<{
      series_id: string;
      display_name: string;
      category: string;
      institution: string;
      observation_frequency: string;
      canonical_unit: string;
    }>;
    corporate_events: Array<{
      event_id: string;
      entity_id?: string | null;
      category?: string | null;
      title?: string | null;
      publication_timestamp_utc?: string | null;
      materiality?: string | null;
    }>;
    documents: Array<{
      index_domain: string;
      chunk_id: string;
      source_id?: string | null;
      title?: string | null;
      entity?: string | null;
      publication_date?: string | null;
      reporting_period?: string | null;
      score: number;
      snippet: string;
    }>;
    workspaces: Array<{
      path: string;
      title: string;
      keywords?: string;
    }>;
  };
}

export interface OperationsProviderEntry {
  provider_id: string;
  display_name: string;
  description: string;
  data_categories: string[];
  operations_supported: string[];
  publication_cadence: string;
  auth_required: boolean;
  local_available: boolean;
  hosted_eligible: boolean;
  enabled: boolean;
  health_status: string;
  status_note?: string | null;
  live_health?: {
    status: string;
    http_status?: number | null;
    checked_at?: string | null;
    message?: string | null;
    cooldown_until_utc?: string | null;
  } | null;
}

export interface FreshnessDatasetEntry {
  dataset_id: string;
  display_name: string;
  expected_observation_cadence?: string | null;
  expected_publication_cadence?: string | null;
  provider_id?: string | null;
  latest_observation?: string | null;
  latest_publication?: string | null;
  latest_acquisition?: string | null;
  age_days?: number | null;
  record_count?: number | null;
  quarantined_records?: number | null;
  chunk_count?: number | null;
  index_version?: string | null;
  freshness_status: string;
  delay_cause: string;
  note?: string | null;
}

export interface OpsJobRecord {
  job_id: string;
  job_type: string;
  provider_id?: string | null;
  targets?: string[];
  priority: number;
  state: string;
  attempt_count: number;
  max_attempts: number;
  created_at_utc: string;
  updated_at_utc: string;
  scheduled_at_utc?: string | null;
  started_at_utc?: string | null;
  ended_at_utc?: string | null;
  duration_seconds?: number | null;
  outputs_persisted: boolean;
  validation_verified: boolean;
  record_counts?: Record<string, number>;
  error_category?: string | null;
  error_message?: string | null;
}

export interface OperationsOverviewResponse {
  deployment_mode: string;
  scheduler: {
    running: boolean;
    pid?: number | null;
    profile?: string | null;
    started_at_utc?: string | null;
    last_tick_utc?: string | null;
    jobs_executed?: number;
  };
  jobs_summary: {
    jobs_total: number;
    running: number;
    pending_or_queued: number;
    failed: number;
    requires_review: number;
    completed: number;
    recent_jobs: OpsJobRecord[];
  };
  providers: OperationsProviderEntry[];
  freshness: {
    evaluated_at_utc: string;
    is_public_mode: boolean;
    summary_counts: Record<string, number>;
    datasets: FreshnessDatasetEntry[];
    provider_constraints: Array<{
      provider_id: string;
      status: string;
      note?: string | null;
    }>;
  };
  versions: {
    computed_at_utc?: string;
    aggregate_version?: string;
    components: Record<
      string,
      {
        exists: boolean;
        path?: string;
        size_bytes?: number;
        modified_at_utc?: string | null;
        version?: string;
        chunk_count?: number;
        source_count?: number;
        vector_index_available?: boolean;
        embedding_model_id?: string | null;
        observations?: number;
      }
    >;
  };
  pending_review_total: number;
  storage: {
    buckets: Array<{ bucket: string; exists?: boolean; file_count?: number; size_bytes?: number; size_mb: number }>;
    total_mb: number;
  };
}

export interface ReviewQueueItem {
  staged_id: string;
  batch_id?: string;
  company_id?: string;
  metric_id?: string;
  period_id?: string;
  reporting_scope?: string;
  value?: number | null;
  unit?: string | null;
  validation_status?: string;
  validation_notes?: string | null;
}

export interface LocalReviewQueueResponse {
  total_pending_review: number;
  fundamentals_staged_pending: number;
  fundamentals_items: ReviewQueueItem[];
  corporate_review_count: number;
  corporate_items: Array<Record<string, unknown>>;
  regulatory_quarantined_count: number;
  regulatory_items: Array<Record<string, unknown>>;
}

export interface UnifiedBriefingCatalogResponse {
  unified_briefings: Array<{
    briefing_id: string;
    title: string;
    domain: string;
    description: string;
  }>;
  corporate_reports: Array<{
    report_type: string;
    title: string;
    description?: string;
    requires_entity?: boolean;
  }>;
  regulatory_reports: Array<{
    report_type: string;
    title: string;
    description?: string;
  }>;
}

export interface UnifiedBriefingResponse {
  briefing_id: string;
  title: string;
  generated_at_utc: string;
  analysis_period: string;
  data_as_of_date: string;
  financial_scope: string;
  methodology: string;
  source_coverage: Record<string, unknown>;
  sections: Array<{
    heading: string;
    data: unknown;
  }>;
  citations: Array<Record<string, unknown>>;
  limitations: string[];
  missing_data_disclosures: string[];
  deterministic_no_external_llm: boolean;
  exported_content?: string;
}

export function fetchSystemCapabilities(
  signal?: AbortSignal,
): Promise<SystemCapabilitiesResponse> {
  return apiFetch<SystemCapabilitiesResponse>("/api/v1/system/capabilities", {
    signal,
  });
}

export function fetchUnifiedSearch(
  q: string,
  limitPerGroup = 6,
  signal?: AbortSignal,
): Promise<UnifiedSearchResponse> {
  return apiFetch<UnifiedSearchResponse>("/api/v1/search", {
    params: { q, limit_per_group: limitPerGroup },
    signal,
  });
}

export function fetchOperationsOverview(
  signal?: AbortSignal,
): Promise<OperationsOverviewResponse> {
  return apiFetch<OperationsOverviewResponse>("/api/v1/operations/overview", {
    signal,
  });
}

export function fetchUnifiedBriefingsCatalog(
  signal?: AbortSignal,
): Promise<UnifiedBriefingCatalogResponse> {
  return apiFetch<UnifiedBriefingCatalogResponse>(
    "/api/v1/operations/briefings/catalog",
    { signal },
  );
}

export function postGenerateUnifiedBriefing(
  payload: {
    briefing_id: string;
    company_id?: string;
    as_of_date?: string | null;
    export_format?: "json" | "markdown" | "html";
  },
  signal?: AbortSignal,
): Promise<UnifiedBriefingResponse> {
  return apiFetch<UnifiedBriefingResponse>(
    "/api/v1/operations/briefings/generate",
    {
      signal,
      init: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    },
  );
}

export function fetchLocalJobs(
  params?: { state?: string; limit?: number },
  signal?: AbortSignal,
): Promise<{ total: number; jobs: OpsJobRecord[] }> {
  return apiFetch<{ total: number; jobs: OpsJobRecord[] }>(
    "/api/v1/local/operations/jobs",
    { params, signal },
  );
}

export function postLocalSync(payload: {
  category: "all" | "market" | "corporate" | "fundamentals" | "regulatory" | "documents";
  provider_id?: string | null;
  company_id?: string | null;
  dry_run?: boolean;
}): Promise<{ dry_run?: boolean; submitted: number; planned_jobs?: OpsJobRecord[]; executed: OpsJobRecord[] }> {
  return apiFetch<{ dry_run?: boolean; submitted: number; planned_jobs?: OpsJobRecord[]; executed: OpsJobRecord[] }>(
    "/api/v1/local/operations/sync",
    {
      init: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    },
  );
}

export function postLocalBackfill(payload: {
  category: "market" | "corporate" | "fundamentals" | "fx" | "telecom-subscribers" | "trai" | "banking" | "regulatory";
  years?: number;
  months?: number;
  dry_run?: boolean;
}): Promise<{ dry_run?: boolean; submitted_job: OpsJobRecord; executed: OpsJobRecord[] }> {
  return apiFetch<{ dry_run?: boolean; submitted_job: OpsJobRecord; executed: OpsJobRecord[] }>(
    "/api/v1/local/operations/backfill",
    {
      init: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    },
  );
}

export function postRetryLocalJob(jobId: string): Promise<OpsJobRecord> {
  return apiFetch<OpsJobRecord>(
    `/api/v1/local/operations/jobs/${encodeURIComponent(jobId)}/retry`,
    { init: { method: "POST" } },
  );
}

export function postCancelLocalJob(jobId: string): Promise<OpsJobRecord> {
  return apiFetch<OpsJobRecord>(
    `/api/v1/local/operations/jobs/${encodeURIComponent(jobId)}/cancel`,
    { init: { method: "POST" } },
  );
}

export function postProcessPendingDocs(
  limit = 10,
): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>(
    "/api/v1/local/operations/documents/process-pending",
    {
      params: { limit },
      init: { method: "POST" },
    },
  );
}

export function fetchLocalReviewQueue(
  signal?: AbortSignal,
): Promise<LocalReviewQueueResponse> {
  return apiFetch<LocalReviewQueueResponse>(
    "/api/v1/local/operations/review-queue",
    { signal },
  );
}

export function postReviewQueueAction(payload: {
  action: "approve" | "reject";
  staged_ids: string[];
  batch_id?: string | null;
  reason?: string;
  promote?: boolean;
}): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>(
    "/api/v1/local/operations/review-queue/action",
    {
      init: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    },
  );
}

export function postCreateBackup(): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>("/api/v1/local/operations/backup", {
    init: { method: "POST" },
  });
}

export function postTestLocalLlmConnection(payload: {
  provider: "gemini" | "groq" | "ollama";
  model?: string | null;
  ollama_base_url?: string | null;
  apiKey?: string | null;
}): Promise<{
  ok: boolean;
  provider?: string;
  model?: string;
  latency_ms?: number;
  message?: string;
  error?: string;
}> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (payload.apiKey?.trim()) {
    headers["X-Quantour-LLM-Key"] = payload.apiKey.trim();
  }
  return apiFetch("/api/v1/local/operations/llm/test-connection", {
    init: {
      method: "POST",
      headers,
      body: JSON.stringify({
        provider: payload.provider,
        model: payload.model?.trim() || null,
        ollama_base_url: payload.ollama_base_url?.trim() || null,
      }),
    },
  });
}
