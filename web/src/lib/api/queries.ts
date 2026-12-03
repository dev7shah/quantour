"use client";

import { useMutation, useQuery, type UseMutationOptions, type UseQueryOptions } from "@tanstack/react-query";
import {
  fetchAnalystCatalog,
  fetchAnalystStatus,
  fetchAnalystSuggestions,
  fetchBankingOverview,
  fetchBankingPillar,
  fetchBankingSectorContext,
  fetchBenchmarkMatrix,
  fetchBenchmarks,
  fetchCapexIntensity,
  fetchCompanies,
  fetchCompareEntities,
  fetchDatasetMeta,
  fetchDecomposition,
  fetchEvaluationBenchmarkMeta,
  fetchEvaluationCases,
  fetchEvaluationLatest,
  fetchGrowth,
  fetchHealth,
  fetchIndAs116Reconciliation,
  fetchIndustries,
  fetchInsights,
  fetchMarketOverview,
  fetchMarketShare,
  fetchMetrics,
  fetchObservationDetail,
  fetchObservationEvidence,
  fetchPeriods,
  fetchQualityOverview,
  fetchRagCoverage,
  fetchRagStatus,
  fetchReportArtifact,
  fetchReportArtifacts,
  fetchReportConfig,
  fetchScopes,
  fetchSourceDetail,
  fetchSources,
  fetchTimeseries,
  postAnalystAsk,
  postRagSearch,
  postGenerateReport,
  postReviewReport,
  postValidateReport,
  QuantourApiError,
} from "./client";
import type {
  AnalystAskRequest,
  AnalystAskResponse,
  AnalystCatalogResponse,
  AnalystStatusResponse,
  AnalystSuggestionsParams,
  AnalystSuggestionsResponse,
  BankingOverviewParams,
  BankingOverviewResponse,
  BankingPillarAnalyticsResponse,
  BankingPillarParams,
  BankingSectorContextParams,
  BankingSectorContextResponse,
  BenchmarkMatrixParams,
  BenchmarkMatrixResponse,
  BenchmarksParams,
  CapexIntensityParams,
  CapexIntensityResponse,
  CompanyListResponse,
  CompareEntitiesParams,
  CompetitiveBenchmarkResponse,
  DataQualityOverviewResponse,
  DatasetMetadataResponse,
  DecompositionParams,
  EvaluationBenchmarkMetaResponse,
  EvaluationCasesParams,
  EvaluationCasesResponse,
  EvaluationLatestResponse,
  GrowthAnalyticsResponse,
  GrowthParams,
  HealthResponse,
  HistoricalComparisonModel,
  IndAs116Params,
  IndAs116ReconciliationResponse,
  IndustryListResponse,
  InsightsListResponse,
  InsightsParams,
  MarketOverviewParams,
  MarketOverviewResponse,
  MarketShareHHIResponse,
  MarketShareParams,
  MetricListResponse,
  ObservationEvidenceListResponse,
  ObservationEvidenceModel,
  ObservationEvidenceParams,
  PeriodListResponse,
  QualityOverviewParams,
  RagCoverageParams,
  RagCoverageResponse,
  RagSearchRequest,
  RagSearchResponse,
  RagStatusParams,
  RagStatusResponse,
  ReportArtifactListResponse,
  ReportArtifactModel,
  ReportConfigOptionsResponse,
  ReportGenerateRequest,
  ReportReviewRequest,
  ReportValidateRequest,
  ScopeCatalogResponse,
  SourceDetailResponse,
  SourceProvenanceListResponse,
  SourcesParams,
  TelecomDecompositionResponse,
  TimeseriesParams,
  TimeseriesResponse,
} from "./types";

const STALE_CATALOG_MS = 5 * 60 * 1000;
const STALE_ANALYTICS_MS = 2 * 60 * 1000;
const STALE_HEALTH_MS = 30 * 1000;

export function shouldRetryQuantourQuery(
  failureCount: number,
  error: unknown,
): boolean {
  if (error instanceof QuantourApiError && error.isNonRetryableClientError) {
    return false;
  }
  return failureCount < 3;
}

export function getQuantourRetryDelay(attemptIndex: number): number {
  return Math.min(1500 * 2 ** Math.max(0, attemptIndex), 10000);
}

export type QuantourQueryOptions<TData> = Omit<
  UseQueryOptions<TData, QuantourApiError>,
  "queryKey" | "queryFn"
>;

export const quantourQueryKeys = {
  health: () => ["quantour", "/api/v1/health", {}] as const,
  datasetMeta: () => ["quantour", "/api/v1/meta/dataset", {}] as const,
  industries: () => ["quantour", "/api/v1/industries", {}] as const,
  companies: (industryId: string) =>
    ["quantour", "/api/v1/industries/{industry_id}/companies", { industryId }] as const,
  periods: (industryId: string) =>
    ["quantour", "/api/v1/industries/{industry_id}/periods", { industryId }] as const,
  metrics: (industryId: string) =>
    ["quantour", "/api/v1/industries/{industry_id}/metrics", { industryId }] as const,
  scopes: (industryId: string) =>
    ["quantour", "/api/v1/industries/{industry_id}/scopes", { industryId }] as const,
  marketOverview: (params?: MarketOverviewParams) =>
    ["quantour", "/api/v1/analytics/market-overview", params ?? {}] as const,
  timeseries: (params: TimeseriesParams) =>
    ["quantour", "/api/v1/analytics/timeseries", params] as const,
  growth: (params: GrowthParams) =>
    ["quantour", "/api/v1/analytics/growth", params] as const,
  benchmarks: (params: BenchmarksParams) =>
    ["quantour", "/api/v1/analytics/benchmarks", params] as const,
  benchmarkMatrix: (params: BenchmarkMatrixParams) =>
    ["quantour", "/api/v1/analytics/benchmarks/matrix", params] as const,
  compareEntities: (params: CompareEntitiesParams) =>
    ["quantour", "/api/v1/analytics/compare/entities", params] as const,
  marketShare: (params?: MarketShareParams) =>
    ["quantour", "/api/v1/analytics/telecom/market-share", params ?? {}] as const,
  decomposition: (params?: DecompositionParams) =>
    ["quantour", "/api/v1/analytics/telecom/decomposition", params ?? {}] as const,
  indAs116Reconciliation: (params?: IndAs116Params) =>
    [
      "quantour",
      "/api/v1/analytics/telecom/indas116-reconciliation",
      params ?? {},
    ] as const,
  capexIntensity: (params?: CapexIntensityParams) =>
    ["quantour", "/api/v1/analytics/telecom/capex-intensity", params ?? {}] as const,
  bankingOverview: (params?: BankingOverviewParams) =>
    ["quantour", "/api/v1/analytics/banking/overview", params ?? {}] as const,
  bankingPillar: (pillar: string, params?: BankingPillarParams) =>
    ["quantour", `/api/v1/analytics/banking/${pillar}`, params ?? {}] as const,
  bankingSectorContext: (params?: BankingSectorContextParams) =>
    ["quantour", "/api/v1/analytics/banking/sector-context", params ?? {}] as const,
  insights: (params?: InsightsParams) =>
    ["quantour", "/api/v1/insights", params ?? {}] as const,
  observationEvidence: (params?: ObservationEvidenceParams) =>
    ["quantour", "/api/v1/evidence/observations", params ?? {}] as const,
  observationDetail: (observationId: string) =>
    [
      "quantour",
      "/api/v1/evidence/observations/{observation_id}",
      { observationId },
    ] as const,
  sources: (params?: SourcesParams) =>
    ["quantour", "/api/v1/evidence/sources", params ?? {}] as const,
  sourceDetail: (sourceId: string) =>
    ["quantour", "/api/v1/evidence/sources/{source_id}", { sourceId }] as const,
  qualityOverview: (params?: QualityOverviewParams) =>
    ["quantour", "/api/v1/quality/overview", params ?? {}] as const,
  analystStatus: () => ["quantour", "/api/v1/analyst/status", {}] as const,
  analystCatalog: () => ["quantour", "/api/v1/analyst/catalog", {}] as const,
  analystSuggestions: (params?: AnalystSuggestionsParams) =>
    ["quantour", "/api/v1/analyst/suggestions", params ?? {}] as const,
  ragStatus: (params?: RagStatusParams) =>
    ["quantour", "/api/v1/rag/status", params ?? {}] as const,
  ragCoverage: (params?: RagCoverageParams) =>
    ["quantour", "/api/v1/rag/coverage", params ?? {}] as const,
  evaluationLatest: (industryId = "telecom") =>
    ["quantour", "/api/v1/evaluation/latest", { industryId }] as const,
  evaluationCases: (params?: EvaluationCasesParams) =>
    ["quantour", "/api/v1/evaluation/cases", params ?? {}] as const,
  evaluationBenchmarkMeta: (industryId = "telecom") =>
    ["quantour", "/api/v1/evaluation/benchmark-meta", { industryId }] as const,
  reportConfig: (industryId = "telecom") =>
    ["quantour", "/api/v1/reports/config", { industryId }] as const,
  reportArtifacts: (industryId?: string) =>
    ["quantour", "/api/v1/reports/artifacts", { industryId: industryId ?? "all" }] as const,
  reportArtifact: (reportId: string) =>
    ["quantour", "/api/v1/reports/artifacts/{report_id}", { reportId }] as const,
};

// ---------------------------------------------------------------------------
// System & Catalog Hooks
// ---------------------------------------------------------------------------

export function useHealth(options?: QuantourQueryOptions<HealthResponse>) {
  return useQuery({
    queryKey: quantourQueryKeys.health(),
    queryFn: ({ signal }) => fetchHealth(signal),
    staleTime: STALE_HEALTH_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useDatasetMeta(
  options?: QuantourQueryOptions<DatasetMetadataResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.datasetMeta(),
    queryFn: ({ signal }) => fetchDatasetMeta(signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useIndustries(
  options?: QuantourQueryOptions<IndustryListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.industries(),
    queryFn: ({ signal }) => fetchIndustries(signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useCompanies(
  industryId: string,
  options?: QuantourQueryOptions<CompanyListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.companies(industryId),
    queryFn: ({ signal }) => fetchCompanies(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(industryId) && (options?.enabled ?? true),
  });
}

export function usePeriods(
  industryId: string,
  options?: QuantourQueryOptions<PeriodListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.periods(industryId),
    queryFn: ({ signal }) => fetchPeriods(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(industryId) && (options?.enabled ?? true),
  });
}

export function useMetrics(
  industryId: string,
  options?: QuantourQueryOptions<MetricListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.metrics(industryId),
    queryFn: ({ signal }) => fetchMetrics(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(industryId) && (options?.enabled ?? true),
  });
}

export function useScopes(
  industryId: string,
  options?: QuantourQueryOptions<ScopeCatalogResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.scopes(industryId),
    queryFn: ({ signal }) => fetchScopes(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(industryId) && (options?.enabled ?? true),
  });
}

// ---------------------------------------------------------------------------
// Analytics Hooks
// ---------------------------------------------------------------------------

export function useMarketOverview(
  params?: MarketOverviewParams,
  options?: QuantourQueryOptions<MarketOverviewResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.marketOverview(params),
    queryFn: ({ signal }) => fetchMarketOverview(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useTimeseries(
  params: TimeseriesParams,
  options?: QuantourQueryOptions<TimeseriesResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.timeseries(params),
    queryFn: ({ signal }) => fetchTimeseries(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(params.metric_id) && (options?.enabled ?? true),
  });
}

export function useGrowth(
  params: GrowthParams,
  options?: QuantourQueryOptions<GrowthAnalyticsResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.growth(params),
    queryFn: ({ signal }) => fetchGrowth(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(params.metric_id) && (options?.enabled ?? true),
  });
}

export function useBenchmarks(
  params: BenchmarksParams,
  options?: QuantourQueryOptions<CompetitiveBenchmarkResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.benchmarks(params),
    queryFn: ({ signal }) => fetchBenchmarks(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled:
      Boolean(params.metric_id && params.period_id) &&
      (options?.enabled ?? true),
  });
}

export function useBenchmarkMatrix(
  params: BenchmarkMatrixParams,
  options?: QuantourQueryOptions<BenchmarkMatrixResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.benchmarkMatrix(params),
    queryFn: ({ signal }) => fetchBenchmarkMatrix(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled:
      Boolean(params.metric_id && params.scope_group) &&
      (options?.enabled ?? true),
  });
}

export function useCompareEntities(
  params: CompareEntitiesParams,
  options?: QuantourQueryOptions<HistoricalComparisonModel>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.compareEntities(params),
    queryFn: ({ signal }) => fetchCompareEntities(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled:
      Boolean(
        params.company_a &&
          params.company_b &&
          params.metric_id &&
          params.period_id,
      ) && (options?.enabled ?? true),
  });
}

export function useMarketShare(
  params?: MarketShareParams,
  options?: QuantourQueryOptions<MarketShareHHIResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.marketShare(params),
    queryFn: ({ signal }) => fetchMarketShare(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useDecomposition(
  params?: DecompositionParams,
  options?: QuantourQueryOptions<TelecomDecompositionResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.decomposition(params),
    queryFn: ({ signal }) => fetchDecomposition(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useIndAs116Reconciliation(
  params?: IndAs116Params,
  options?: QuantourQueryOptions<IndAs116ReconciliationResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.indAs116Reconciliation(params),
    queryFn: ({ signal }) => fetchIndAs116Reconciliation(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useCapexIntensity(
  params?: CapexIntensityParams,
  options?: QuantourQueryOptions<CapexIntensityResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.capexIntensity(params),
    queryFn: ({ signal }) => fetchCapexIntensity(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useBankingOverview(
  params?: BankingOverviewParams,
  options?: QuantourQueryOptions<BankingOverviewResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.bankingOverview(params),
    queryFn: ({ signal }) => fetchBankingOverview(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useBankingPillar(
  pillar:
    | "nii-nim"
    | "deposits-advances"
    | "funding-casa"
    | "asset-quality"
    | "profitability"
    | "capital-adequacy",
  params?: BankingPillarParams,
  options?: QuantourQueryOptions<BankingPillarAnalyticsResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.bankingPillar(pillar, params),
    queryFn: ({ signal }) => fetchBankingPillar(pillar, params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useBankingSectorContext(
  params?: BankingSectorContextParams,
  options?: QuantourQueryOptions<BankingSectorContextResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.bankingSectorContext(params),
    queryFn: ({ signal }) => fetchBankingSectorContext(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

// ---------------------------------------------------------------------------
// Intelligence, Evidence & Quality Hooks
// ---------------------------------------------------------------------------

export function useInsights(
  params?: InsightsParams,
  options?: QuantourQueryOptions<InsightsListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.insights(params),
    queryFn: ({ signal }) => fetchInsights(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useObservationEvidence(
  params?: ObservationEvidenceParams,
  options?: QuantourQueryOptions<ObservationEvidenceListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.observationEvidence(params),
    queryFn: ({ signal }) => fetchObservationEvidence(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useObservationDetail(
  observationId: string,
  options?: QuantourQueryOptions<ObservationEvidenceModel>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.observationDetail(observationId),
    queryFn: ({ signal }) => fetchObservationDetail(observationId, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(observationId) && (options?.enabled ?? true),
  });
}

export function useSources(
  params?: SourcesParams,
  options?: QuantourQueryOptions<SourceProvenanceListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.sources(params),
    queryFn: ({ signal }) => fetchSources(params, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useSourceDetail(
  sourceId: string,
  options?: QuantourQueryOptions<SourceDetailResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.sourceDetail(sourceId),
    queryFn: ({ signal }) => fetchSourceDetail(sourceId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(sourceId) && (options?.enabled ?? true),
  });
}

export function useQualityOverview(
  params?: QualityOverviewParams,
  options?: QuantourQueryOptions<DataQualityOverviewResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.qualityOverview(params),
    queryFn: ({ signal }) => fetchQualityOverview(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

// ---------------------------------------------------------------------------
// Phase 5: AI Analyst Hooks & Mutation
// ---------------------------------------------------------------------------

export function useAnalystStatus(
  options?: QuantourQueryOptions<AnalystStatusResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.analystStatus(),
    queryFn: ({ signal }) => fetchAnalystStatus(signal),
    staleTime: STALE_HEALTH_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useAnalystCatalog(
  options?: QuantourQueryOptions<AnalystCatalogResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.analystCatalog(),
    queryFn: ({ signal }) => fetchAnalystCatalog(signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useAnalystSuggestions(
  params?: AnalystSuggestionsParams,
  options?: QuantourQueryOptions<AnalystSuggestionsResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.analystSuggestions(params),
    queryFn: ({ signal }) => fetchAnalystSuggestions(params, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useAskAnalyst(
  options?: Omit<
    UseMutationOptions<AnalystAskResponse, QuantourApiError, AnalystAskRequest>,
    "mutationFn"
  >,
) {
  return useMutation<AnalystAskResponse, QuantourApiError, AnalystAskRequest>({
    mutationFn: (payload) => postAnalystAsk(payload),
    ...options,
  });
}

// ---------------------------------------------------------------------------
// Phase 6: Document Intelligence & Hybrid RAG Hooks
// ---------------------------------------------------------------------------

export function useRagStatus(
  params?: RagStatusParams,
  options?: QuantourQueryOptions<RagStatusResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.ragStatus(params),
    queryFn: ({ signal }) => fetchRagStatus(params, signal),
    staleTime: STALE_HEALTH_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useRagCoverage(
  params?: RagCoverageParams,
  options?: QuantourQueryOptions<RagCoverageResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.ragCoverage(params),
    queryFn: ({ signal }) => fetchRagCoverage(params, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useRagSearch(
  options?: Omit<
    UseMutationOptions<RagSearchResponse, QuantourApiError, RagSearchRequest>,
    "mutationFn"
  >,
) {
  return useMutation<RagSearchResponse, QuantourApiError, RagSearchRequest>({
    mutationFn: (payload) => postRagSearch(payload),
    ...options,
  });
}

// ---------------------------------------------------------------------------
// Phase 7: Evaluation Lab Hooks (Read-Only Persisted Artifacts)
// ---------------------------------------------------------------------------

export function useEvaluationLatest(
  industryId = "telecom",
  options?: QuantourQueryOptions<EvaluationLatestResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.evaluationLatest(industryId),
    queryFn: ({ signal }) => fetchEvaluationLatest(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useEvaluationCases(
  params?: EvaluationCasesParams,
  options?: QuantourQueryOptions<EvaluationCasesResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.evaluationCases(params),
    queryFn: ({ signal }) => fetchEvaluationCases(params, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useEvaluationBenchmarkMeta(
  industryId = "telecom",
  options?: QuantourQueryOptions<EvaluationBenchmarkMetaResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.evaluationBenchmarkMeta(industryId),
    queryFn: ({ signal }) => fetchEvaluationBenchmarkMeta(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

// ---------------------------------------------------------------------------
// Phase 8: Research Studio Hooks
// ---------------------------------------------------------------------------

export function useReportConfig(
  industryId = "telecom",
  options?: QuantourQueryOptions<ReportConfigOptionsResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.reportConfig(industryId),
    queryFn: ({ signal }) => fetchReportConfig(industryId, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useReportArtifacts(
  industryId?: string,
  options?: QuantourQueryOptions<ReportArtifactListResponse>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.reportArtifacts(industryId),
    queryFn: ({ signal }) => fetchReportArtifacts(industryId, signal),
    staleTime: STALE_ANALYTICS_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
  });
}

export function useReportArtifact(
  reportId: string | null,
  options?: QuantourQueryOptions<ReportArtifactModel>,
) {
  return useQuery({
    queryKey: quantourQueryKeys.reportArtifact(reportId ?? ""),
    queryFn: ({ signal }) => fetchReportArtifact(reportId!, signal),
    staleTime: STALE_CATALOG_MS,
    retry: shouldRetryQuantourQuery,
    ...options,
    enabled: Boolean(reportId) && (options?.enabled ?? true),
  });
}

export function useGenerateReport(
  options?: Omit<
    UseMutationOptions<ReportArtifactModel, QuantourApiError, ReportGenerateRequest>,
    "mutationFn"
  >,
) {
  return useMutation<ReportArtifactModel, QuantourApiError, ReportGenerateRequest>({
    mutationFn: (payload) => postGenerateReport(payload),
    ...options,
  });
}

export function useValidateReport(
  options?: Omit<
    UseMutationOptions<ReportArtifactModel, QuantourApiError, ReportValidateRequest>,
    "mutationFn"
  >,
) {
  return useMutation<ReportArtifactModel, QuantourApiError, ReportValidateRequest>({
    mutationFn: (payload) => postValidateReport(payload),
    ...options,
  });
}

export function useReviewReport(
  options?: Omit<
    UseMutationOptions<ReportArtifactModel, QuantourApiError, ReportReviewRequest>,
    "mutationFn"
  >,
) {
  return useMutation<ReportArtifactModel, QuantourApiError, ReportReviewRequest>({
    mutationFn: (payload) => postReviewReport(payload),
    ...options,
  });
}
