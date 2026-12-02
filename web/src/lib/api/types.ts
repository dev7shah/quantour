import type { components, operations, paths } from "./openapi.generated";

export type { components, operations, paths };

export type Schemas = components["schemas"];

// ---------------------------------------------------------------------------
// Generic OpenAPI Path Extractors
// ---------------------------------------------------------------------------

export type ApiQueryParams<P extends keyof paths> = paths[P]["get"] extends {
  parameters: { query?: infer Q };
}
  ? NonNullable<Q>
  : never;

export type ApiPathParams<P extends keyof paths> = paths[P]["get"] extends {
  parameters: { path: infer Path };
}
  ? Path
  : never;

export type ApiResponse200<P extends keyof paths> = paths[P]["get"] extends {
  responses: { 200: { content: { "application/json": infer R } } };
}
  ? R
  : never;

// ---------------------------------------------------------------------------
// Shared Provenance, Diagnostics & Error Envelope
// ---------------------------------------------------------------------------

export type SourceReferenceModel = Schemas["SourceReferenceModel"];
export type DiagnosticMessageModel = Schemas["DiagnosticMessageModel"];
export type LimitationItem = Schemas["LimitationItem"];
export type ValidationError = Schemas["ValidationError"];
export type HTTPValidationError = Schemas["HTTPValidationError"];

export interface ApiErrorDetail {
  code: string;
  message: string;
  status_code: number;
  path?: string | null;
  diagnostics?: DiagnosticMessageModel[];
  details?: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

// ---------------------------------------------------------------------------
// System & Metadata Schemas
// ---------------------------------------------------------------------------

export type ApiRootLinksModel = Schemas["ApiRootLinksModel"];
export type ApiRootResponse = Schemas["ApiRootResponse"];
export type HealthResponse = Schemas["HealthResponse"];
export type DatasetCountsModel = Schemas["DatasetCountsModel"];
export type PeriodSpanModel = Schemas["PeriodSpanModel"];
export type DatasetMetadataResponse = Schemas["DatasetMetadataResponse"];

// ---------------------------------------------------------------------------
// Catalog Schemas
// ---------------------------------------------------------------------------

export type IndustryItem = Schemas["IndustryItem"];
export type IndustryListResponse = Schemas["IndustryListResponse"];
export type CompanyProfile = Schemas["CompanyProfile"];
export type CompanyListResponse = Schemas["CompanyListResponse"];
export type PeriodProfile = Schemas["PeriodProfile"];
export type PeriodListResponse = Schemas["PeriodListResponse"];
export type MetricProfile = Schemas["MetricProfile"];
export type MetricListResponse = Schemas["MetricListResponse"];
export type ScopeGroupMetadata = Schemas["ScopeGroupMetadata"];
export type ComparableSeriesItem = Schemas["ComparableSeriesItem"];
export type ScopeCatalogResponse = Schemas["ScopeCatalogResponse"];

// ---------------------------------------------------------------------------
// Analytics Schemas
// ---------------------------------------------------------------------------

export type MarketOverviewResponse = Schemas["MarketOverviewResponse"];
export type MarketOverviewKpisModel = Schemas["MarketOverviewKpisModel"];
export type MarketOverviewHistoricalSeriesModel =
  Schemas["MarketOverviewHistoricalSeriesModel"];
export type MarketOverviewCoverageSummaryModel =
  Schemas["MarketOverviewCoverageSummaryModel"];

export type TimeseriesResponse = Schemas["TimeseriesResponse"];
export type GrowthAnalyticsResponse = Schemas["GrowthAnalyticsResponse"];
export type GrowthObservationModel = Schemas["GrowthObservationModel"];
export type MovingAveragePointModel = Schemas["MovingAveragePointModel"];
export type IndexedPointModel = Schemas["IndexedPointModel"];
export type CAGRResultModel = Schemas["CAGRResultModel"];
export type AnomalyDetectionModel = Schemas["AnomalyDetectionModel"];

export type CompetitiveBenchmarkResponse =
  Schemas["CompetitiveBenchmarkResponse"];
export type PeerAggregateModel = Schemas["PeerAggregateModel"];
export type PeerRankEntryModel = Schemas["PeerRankEntryModel"];
export type BenchmarkMatrixResponse = Schemas["BenchmarkMatrixResponse"];
export type BenchmarkMatrixPeriodItem = Schemas["BenchmarkMatrixPeriodItem"];
export type HistoricalComparisonModel = Schemas["HistoricalComparisonModel"];

export type MarketShareHHIResponse = Schemas["MarketShareHHIResponse"];
export type HHIResultModel = Schemas["HHIResultModel"];
export type QuarantinedShareRecordModel = Schemas["QuarantinedShareRecordModel"];

export type TelecomDecompositionResponse =
  Schemas["TelecomDecompositionResponse"];
export type TelecomDecompositionModel = Schemas["TelecomDecompositionModel"];

export type IndAs116ReconciliationResponse =
  Schemas["IndAs116ReconciliationResponse"];
export type IndAs116ReconciliationItem = Schemas["IndAs116ReconciliationItem"];
export type IndAs116ValuesModel = Schemas["IndAs116ValuesModel"];

export type CapexIntensityResponse = Schemas["CapexIntensityResponse"];
export type CapexIntensityItem = Schemas["CapexIntensityItem"];
export type CapexIntensityValuesModel = Schemas["CapexIntensityValuesModel"];

// ---------------------------------------------------------------------------
// Intelligence, Evidence & Quality Schemas
// ---------------------------------------------------------------------------

export type InsightsListResponse = Schemas["InsightsListResponse"];
export type InsightItemModel = Schemas["InsightItemModel"];
export type SupportingMetricItem = Schemas["SupportingMetricItem"];

export type ObservationEvidenceListResponse =
  Schemas["ObservationEvidenceListResponse"];
export type ObservationEvidenceModel = Schemas["ObservationEvidenceModel"];
export type SourceProvenanceListResponse =
  Schemas["SourceProvenanceListResponse"];
export type SourceProvenanceModel = Schemas["SourceProvenanceModel"];
export type SourceDetailResponse = Schemas["SourceDetailResponse"];

export type DataQualityOverviewResponse = Schemas["DataQualityOverviewResponse"];
export type QualitySummaryCountsModel = Schemas["QualitySummaryCountsModel"];
export type ValueStateBreakdownItem = Schemas["ValueStateBreakdownItem"];
export type ProvenanceFieldSummaryItem = Schemas["ProvenanceFieldSummaryItem"];
export type CoverageCellModel = Schemas["CoverageCellModel"];
export type ValidationIssueModel = Schemas["ValidationIssueModel"];

// ---------------------------------------------------------------------------
// Endpoint Query Parameter Types (derived directly from OpenAPI paths)
// ---------------------------------------------------------------------------

export type MarketOverviewParams =
  ApiQueryParams<"/api/v1/analytics/market-overview">;
export type TimeseriesParams = ApiQueryParams<"/api/v1/analytics/timeseries">;
export type GrowthParams = ApiQueryParams<"/api/v1/analytics/growth">;
export type BenchmarksParams = ApiQueryParams<"/api/v1/analytics/benchmarks">;
export type BenchmarkMatrixParams =
  ApiQueryParams<"/api/v1/analytics/benchmarks/matrix">;
export type CompareEntitiesParams =
  ApiQueryParams<"/api/v1/analytics/compare/entities">;
export type MarketShareParams =
  ApiQueryParams<"/api/v1/analytics/telecom/market-share">;
export type DecompositionParams =
  ApiQueryParams<"/api/v1/analytics/telecom/decomposition">;
export type IndAs116Params =
  ApiQueryParams<"/api/v1/analytics/telecom/indas116-reconciliation">;
export type CapexIntensityParams =
  ApiQueryParams<"/api/v1/analytics/telecom/capex-intensity">;
export type InsightsParams = ApiQueryParams<"/api/v1/insights">;
export type ObservationEvidenceParams =
  ApiQueryParams<"/api/v1/evidence/observations">;
export type SourcesParams = ApiQueryParams<"/api/v1/evidence/sources">;
export type QualityOverviewParams =
  ApiQueryParams<"/api/v1/quality/overview">;

// ---------------------------------------------------------------------------
// Domain Literals Derived from OpenAPI Schemas
// ---------------------------------------------------------------------------

export type AnalyticsStatus = TimeseriesResponse["status"];
export type DiagnosticSeverity = DiagnosticMessageModel["severity"];
export type TieMethod = NonNullable<BenchmarksParams["tie_method"]>;
export type InsightCategory = NonNullable<InsightsParams["category"]>;
export type ValidationStatus = NonNullable<
  ObservationEvidenceParams["validation_status"]
>;

// ---------------------------------------------------------------------------
// Phase 5: AI Analyst & Constrained Text-to-SQL Schemas
// ---------------------------------------------------------------------------

export type AnalystAskRequest = Schemas["AnalystAskRequest"];
export type AnalystAskResponse = Schemas["AnalystAskResponse"];
export type AnalystClarificationOptionModel =
  Schemas["AnalystClarificationOptionModel"];
export type AnalystChartSpecModel = Schemas["AnalystChartSpecModel"];
export type AnalystChartSeriesModel = Schemas["AnalystChartSeriesModel"];
export type AnalystChartPointModel = Schemas["AnalystChartPointModel"];
export type AnalystToolTraceModel = Schemas["AnalystToolTraceModel"];
export type AnalystLLMTelemetryModel = Schemas["AnalystLLMTelemetryModel"];
export type AnalystSuggestionItem = Schemas["AnalystSuggestionItem"];
export type AnalystSuggestionsResponse = Schemas["AnalystSuggestionsResponse"];
export type AnalystStatusResponse = Schemas["AnalystStatusResponse"];
export type AnalystCatalogResponse = Schemas["AnalystCatalogResponse"];
export type AnalystSuggestionsParams =
  ApiQueryParams<"/api/v1/analyst/suggestions">;
