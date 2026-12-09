import { DEFAULT_API_BASE_URL } from "@/lib/constants";
import type {
  AnalystAskRequest,
  AnalystAskResponse,
  AnalystCatalogResponse,
  AnalystStatusResponse,
  AnalystSuggestionsParams,
  AnalystSuggestionsResponse,
  ApiErrorEnvelope,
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
  DiagnosticMessageModel,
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
  ReportExportRequest,
  ReportGenerateRequest,
  ReportReviewRequest,
  ReportTemplatesResponse,
  ReportValidateRequest,
  ScopeCatalogResponse,
  SourceDetailResponse,
  SourceProvenanceListResponse,
  SourcesParams,
  TelecomDecompositionResponse,
  TimeseriesParams,
  TimeseriesResponse,
} from "./types";

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

export class QuantourApiError extends Error {
  readonly statusCode: number;
  readonly code: string;
  readonly path: string | null;
  readonly diagnostics: DiagnosticMessageModel[];
  readonly details: Record<string, unknown>;

  constructor(
    message: string,
    options: {
      statusCode: number;
      code: string;
      path?: string | null;
      diagnostics?: DiagnosticMessageModel[];
      details?: Record<string, unknown>;
    },
  ) {
    super(message);
    this.name = "QuantourApiError";
    this.statusCode = options.statusCode;
    this.code = options.code;
    this.path = options.path ?? null;
    this.diagnostics = options.diagnostics ?? [];
    this.details = options.details ?? {};
  }

  get isNonRetryableClientError(): boolean {
    return (
      this.statusCode === 400 ||
      this.statusCode === 403 ||
      this.statusCode === 404 ||
      this.statusCode === 422
    );
  }
}

export type QueryParamValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | readonly string[];

export function buildQueryString(
  params?: Record<string, QueryParamValue>,
): string {
  if (!params) return "";
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null && item !== "") {
          search.append(key, String(item));
        }
      }
      continue;
    }
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

function isErrorEnvelope(payload: unknown): payload is ApiErrorEnvelope {
  if (typeof payload !== "object" || payload === null) return false;
  const candidate = payload as Partial<ApiErrorEnvelope>;
  return (
    typeof candidate.error === "object" &&
    candidate.error !== null &&
    typeof candidate.error.message === "string" &&
    typeof candidate.error.code === "string"
  );
}

async function parseErrorResponse(
  response: Response,
  requestPath: string,
): Promise<QuantourApiError> {
  let rawText = "";
  try {
    rawText = await response.text();
  } catch {
    return new QuantourApiError(
      `API request failed with HTTP ${response.status} ${response.statusText}`,
      {
        statusCode: response.status,
        code: "HTTP_ERROR",
        path: requestPath,
      },
    );
  }

  if (rawText) {
    try {
      const parsed: unknown = JSON.parse(rawText);
      if (isErrorEnvelope(parsed)) {
        const err = parsed.error;
        return new QuantourApiError(err.message, {
          statusCode: err.status_code ?? response.status,
          code: err.code,
          path: err.path ?? requestPath,
          diagnostics: err.diagnostics ?? [],
          details: err.details ?? {},
        });
      }
      if (
        typeof parsed === "object" &&
        parsed !== null &&
        "detail" in parsed
      ) {
        const detail = (parsed as { detail: unknown }).detail;
        const message =
          typeof detail === "string"
            ? detail
            : `API request failed with HTTP ${response.status}`;
        return new QuantourApiError(message, {
          statusCode: response.status,
          code: "FASTAPI_VALIDATION_ERROR",
          path: requestPath,
          details: typeof detail === "object" && detail !== null ? { detail } : {},
        });
      }
    } catch {
      // Fallback to raw text below
    }
  }

  return new QuantourApiError(
    rawText || `API request failed with HTTP ${response.status}`,
    {
      statusCode: response.status,
      code: "HTTP_ERROR",
      path: requestPath,
    },
  );
}

export interface ApiFetchOptions {
  params?: Record<string, QueryParamValue>;
  signal?: AbortSignal;
  init?: Omit<RequestInit, "signal">;
}

export async function apiFetch<T>(
  path: string,
  options?: ApiFetchOptions,
): Promise<T> {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const queryString = buildQueryString(options?.params);
  const url = `${getApiBaseUrl()}${normalizedPath}${queryString}`;

  const response = await fetch(url, {
    method: "GET",
    ...options?.init,
    signal: options?.signal,
    headers: {
      Accept: "application/json",
      ...(options?.init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, normalizedPath);
  }

  return (await response.json()) as T;
}

export async function apiFetchText(
  path: string,
  options?: ApiFetchOptions,
): Promise<string> {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const queryString = buildQueryString(options?.params);
  const url = `${getApiBaseUrl()}${normalizedPath}${queryString}`;

  const response = await fetch(url, {
    method: "GET",
    ...options?.init,
    signal: options?.signal,
    headers: {
      ...(options?.init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response, normalizedPath);
  }

  return await response.text();
}

// ---------------------------------------------------------------------------
// Typed Endpoint Clients
// ---------------------------------------------------------------------------

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/api/v1/health", { signal });
}

export function fetchDatasetMeta(
  signal?: AbortSignal,
): Promise<DatasetMetadataResponse> {
  return apiFetch<DatasetMetadataResponse>("/api/v1/meta/dataset", { signal });
}

export function fetchIndustries(
  signal?: AbortSignal,
): Promise<IndustryListResponse> {
  return apiFetch<IndustryListResponse>("/api/v1/industries", { signal });
}

export function fetchCompanies(
  industryId: string,
  signal?: AbortSignal,
): Promise<CompanyListResponse> {
  return apiFetch<CompanyListResponse>(
    `/api/v1/industries/${encodeURIComponent(industryId)}/companies`,
    { signal },
  );
}

export function fetchPeriods(
  industryId: string,
  signal?: AbortSignal,
): Promise<PeriodListResponse> {
  return apiFetch<PeriodListResponse>(
    `/api/v1/industries/${encodeURIComponent(industryId)}/periods`,
    { signal },
  );
}

export function fetchMetrics(
  industryId: string,
  signal?: AbortSignal,
): Promise<MetricListResponse> {
  return apiFetch<MetricListResponse>(
    `/api/v1/industries/${encodeURIComponent(industryId)}/metrics`,
    { signal },
  );
}

export function fetchScopes(
  industryId: string,
  signal?: AbortSignal,
): Promise<ScopeCatalogResponse> {
  return apiFetch<ScopeCatalogResponse>(
    `/api/v1/industries/${encodeURIComponent(industryId)}/scopes`,
    { signal },
  );
}

export function fetchMarketOverview(
  params?: MarketOverviewParams,
  signal?: AbortSignal,
): Promise<MarketOverviewResponse> {
  return apiFetch<MarketOverviewResponse>("/api/v1/analytics/market-overview", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchTimeseries(
  params: TimeseriesParams,
  signal?: AbortSignal,
): Promise<TimeseriesResponse> {
  return apiFetch<TimeseriesResponse>("/api/v1/analytics/timeseries", {
    params: params as Record<string, QueryParamValue>,
    signal,
  });
}

export function fetchGrowth(
  params: GrowthParams,
  signal?: AbortSignal,
): Promise<GrowthAnalyticsResponse> {
  return apiFetch<GrowthAnalyticsResponse>("/api/v1/analytics/growth", {
    params: params as Record<string, QueryParamValue>,
    signal,
  });
}

export function fetchBenchmarks(
  params: BenchmarksParams,
  signal?: AbortSignal,
): Promise<CompetitiveBenchmarkResponse> {
  return apiFetch<CompetitiveBenchmarkResponse>("/api/v1/analytics/benchmarks", {
    params: params as Record<string, QueryParamValue>,
    signal,
  });
}

export function fetchBenchmarkMatrix(
  params: BenchmarkMatrixParams,
  signal?: AbortSignal,
): Promise<BenchmarkMatrixResponse> {
  return apiFetch<BenchmarkMatrixResponse>(
    "/api/v1/analytics/benchmarks/matrix",
    {
      params: params as Record<string, QueryParamValue>,
      signal,
    },
  );
}

export function fetchCompareEntities(
  params: CompareEntitiesParams,
  signal?: AbortSignal,
): Promise<HistoricalComparisonModel> {
  return apiFetch<HistoricalComparisonModel>(
    "/api/v1/analytics/compare/entities",
    {
      params: params as Record<string, QueryParamValue>,
      signal,
    },
  );
}

export function fetchMarketShare(
  params?: MarketShareParams,
  signal?: AbortSignal,
): Promise<MarketShareHHIResponse> {
  return apiFetch<MarketShareHHIResponse>(
    "/api/v1/analytics/telecom/market-share",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchDecomposition(
  params?: DecompositionParams,
  signal?: AbortSignal,
): Promise<TelecomDecompositionResponse> {
  return apiFetch<TelecomDecompositionResponse>(
    "/api/v1/analytics/telecom/decomposition",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchIndAs116Reconciliation(
  params?: IndAs116Params,
  signal?: AbortSignal,
): Promise<IndAs116ReconciliationResponse> {
  return apiFetch<IndAs116ReconciliationResponse>(
    "/api/v1/analytics/telecom/indas116-reconciliation",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchCapexIntensity(
  params?: CapexIntensityParams,
  signal?: AbortSignal,
): Promise<CapexIntensityResponse> {
  return apiFetch<CapexIntensityResponse>(
    "/api/v1/analytics/telecom/capex-intensity",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// Banking Analytics Fetchers (Phase 9)
// ---------------------------------------------------------------------------

export function fetchBankingOverview(
  params?: BankingOverviewParams,
  signal?: AbortSignal,
): Promise<BankingOverviewResponse> {
  return apiFetch<BankingOverviewResponse>("/api/v1/analytics/banking/overview", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchBankingPillar(
  pillar:
    | "nii-nim"
    | "deposits-advances"
    | "funding-casa"
    | "asset-quality"
    | "profitability"
    | "capital-adequacy",
  params?: BankingPillarParams,
  signal?: AbortSignal,
): Promise<BankingPillarAnalyticsResponse> {
  return apiFetch<BankingPillarAnalyticsResponse>(
    `/api/v1/analytics/banking/${pillar}`,
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchBankingSectorContext(
  params?: BankingSectorContextParams,
  signal?: AbortSignal,
): Promise<BankingSectorContextResponse> {
  return apiFetch<BankingSectorContextResponse>(
    "/api/v1/analytics/banking/sector-context",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchInsights(
  params?: InsightsParams,
  signal?: AbortSignal,
): Promise<InsightsListResponse> {
  return apiFetch<InsightsListResponse>("/api/v1/insights", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchObservationEvidence(
  params?: ObservationEvidenceParams,
  signal?: AbortSignal,
): Promise<ObservationEvidenceListResponse> {
  return apiFetch<ObservationEvidenceListResponse>(
    "/api/v1/evidence/observations",
    {
      params: params as Record<string, QueryParamValue> | undefined,
      signal,
    },
  );
}

export function fetchObservationDetail(
  observationId: string,
  signal?: AbortSignal,
): Promise<ObservationEvidenceModel> {
  return apiFetch<ObservationEvidenceModel>(
    `/api/v1/evidence/observations/${encodeURIComponent(observationId)}`,
    { signal },
  );
}

export function fetchSources(
  params?: SourcesParams,
  signal?: AbortSignal,
): Promise<SourceProvenanceListResponse> {
  return apiFetch<SourceProvenanceListResponse>("/api/v1/evidence/sources", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchSourceDetail(
  sourceId: string,
  signal?: AbortSignal,
): Promise<SourceDetailResponse> {
  return apiFetch<SourceDetailResponse>(
    `/api/v1/evidence/sources/${encodeURIComponent(sourceId)}`,
    { signal },
  );
}

export function fetchQualityOverview(
  params?: QualityOverviewParams,
  signal?: AbortSignal,
): Promise<DataQualityOverviewResponse> {
  return apiFetch<DataQualityOverviewResponse>("/api/v1/quality/overview", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

// ---------------------------------------------------------------------------
// Phase 5: AI Analyst Endpoints
// ---------------------------------------------------------------------------

export function fetchAnalystStatus(
  signal?: AbortSignal,
): Promise<AnalystStatusResponse> {
  return apiFetch<AnalystStatusResponse>("/api/v1/analyst/status", { signal });
}

export function fetchAnalystCatalog(
  signal?: AbortSignal,
): Promise<AnalystCatalogResponse> {
  return apiFetch<AnalystCatalogResponse>("/api/v1/analyst/catalog", {
    signal,
  });
}

export function fetchAnalystSuggestions(
  params?: AnalystSuggestionsParams,
  signal?: AbortSignal,
): Promise<AnalystSuggestionsResponse> {
  return apiFetch<AnalystSuggestionsResponse>("/api/v1/analyst/suggestions", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function postAnalystAsk(
  payload: AnalystAskRequest,
  signal?: AbortSignal,
  extraHeaders?: Record<string, string>,
): Promise<AnalystAskResponse> {
  return apiFetch<AnalystAskResponse>("/api/v1/analyst/ask", {
    signal,
    init: {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(extraHeaders ?? {}),
      },
      body: JSON.stringify(payload),
    },
  });
}

// ---------------------------------------------------------------------------
// Phase 6: Document Intelligence & Hybrid RAG Endpoints
// ---------------------------------------------------------------------------

export function fetchRagStatus(
  params?: RagStatusParams,
  signal?: AbortSignal,
): Promise<RagStatusResponse> {
  return apiFetch<RagStatusResponse>("/api/v1/rag/status", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchRagCoverage(
  params?: RagCoverageParams,
  signal?: AbortSignal,
): Promise<RagCoverageResponse> {
  return apiFetch<RagCoverageResponse>("/api/v1/rag/coverage", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function postRagSearch(
  payload: RagSearchRequest,
  signal?: AbortSignal,
): Promise<RagSearchResponse> {
  return apiFetch<RagSearchResponse>("/api/v1/rag/search", {
    signal,
    init: {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    },
  });
}

// ---------------------------------------------------------------------------
// Phase 7: Evaluation Lab (Read-Only Artifacts)
// ---------------------------------------------------------------------------

export function fetchEvaluationLatest(
  industryId = "telecom",
  signal?: AbortSignal,
): Promise<EvaluationLatestResponse> {
  return apiFetch<EvaluationLatestResponse>("/api/v1/evaluation/latest", {
    params: { industry_id: industryId },
    signal,
  });
}

export function fetchEvaluationCases(
  params?: EvaluationCasesParams,
  signal?: AbortSignal,
): Promise<EvaluationCasesResponse> {
  return apiFetch<EvaluationCasesResponse>("/api/v1/evaluation/cases", {
    params: params as Record<string, QueryParamValue> | undefined,
    signal,
  });
}

export function fetchEvaluationBenchmarkMeta(
  industryId = "telecom",
  signal?: AbortSignal,
): Promise<EvaluationBenchmarkMetaResponse> {
  return apiFetch<EvaluationBenchmarkMetaResponse>(
    "/api/v1/evaluation/benchmark-meta",
    {
      params: { industry_id: industryId },
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// Phase 8: Research Studio & Automated Report Generation
// ---------------------------------------------------------------------------

export function fetchReportConfig(
  industryId = "telecom",
  signal?: AbortSignal,
): Promise<ReportConfigOptionsResponse> {
  return apiFetch<ReportConfigOptionsResponse>("/api/v1/reports/config", {
    params: { industry_id: industryId },
    signal,
  });
}

export function fetchReportTemplates(
  industryId?: string,
  signal?: AbortSignal,
): Promise<ReportTemplatesResponse> {
  return apiFetch<ReportTemplatesResponse>("/api/v1/reports/templates", {
    params: industryId ? { industry_id: industryId } : undefined,
    signal,
  });
}

export function fetchReportArtifacts(
  industryId?: string,
  signal?: AbortSignal,
): Promise<ReportArtifactListResponse> {
  return apiFetch<ReportArtifactListResponse>("/api/v1/reports/artifacts", {
    params: industryId ? { industry_id: industryId } : undefined,
    signal,
  });
}

export function fetchReportArtifact(
  reportId: string,
  signal?: AbortSignal,
): Promise<ReportArtifactModel> {
  return apiFetch<ReportArtifactModel>(
    `/api/v1/reports/artifacts/${encodeURIComponent(reportId)}`,
    { signal },
  );
}

export function postGenerateReport(
  payload: ReportGenerateRequest,
  signal?: AbortSignal,
): Promise<ReportArtifactModel> {
  return apiFetch<ReportArtifactModel>("/api/v1/reports/generate", {
    signal,
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}

export function postValidateReport(
  payload: ReportValidateRequest,
  signal?: AbortSignal,
): Promise<ReportArtifactModel> {
  return apiFetch<ReportArtifactModel>("/api/v1/reports/validate", {
    signal,
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}

export function postReviewReport(
  payload: ReportReviewRequest,
  signal?: AbortSignal,
): Promise<ReportArtifactModel> {
  return apiFetch<ReportArtifactModel>("/api/v1/reports/review", {
    signal,
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}

export function postExportReport(
  payload: ReportExportRequest,
  signal?: AbortSignal,
): Promise<string> {
  return apiFetchText("/api/v1/reports/export", {
    signal,
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  });
}
