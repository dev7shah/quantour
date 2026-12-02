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

export type BankingOverviewResponse = Schemas["BankingOverviewResponse"];
export type BankingOverviewKpisModel = Schemas["BankingOverviewKpisModel"];
export type BankingOverviewHistoricalSeriesModel =
  Schemas["BankingOverviewHistoricalSeriesModel"];
export type BankingSectorContextResponse = Schemas["BankingSectorContextResponse"];
export type BankingSectorContextItemModel =
  Schemas["BankingSectorContextItemModel"];
export type BankingPillarAnalyticsResponse =
  Schemas["BankingPillarAnalyticsResponse"];
export type BankingMetricBundleModel = Schemas["BankingMetricBundleModel"];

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
export type BankingOverviewParams =
  ApiQueryParams<"/api/v1/analytics/banking/overview">;
export type BankingPillarParams =
  ApiQueryParams<"/api/v1/analytics/banking/nii-nim">;
export type BankingSectorContextParams =
  ApiQueryParams<"/api/v1/analytics/banking/sector-context">;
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

// ---------------------------------------------------------------------------
// Phase 6: Document Intelligence & Hybrid RAG Schemas
// ---------------------------------------------------------------------------

export type RetrievedEvidenceChunkModel = Schemas["RetrievedEvidenceChunkModel"];
export type RetrievalConflictModel = Schemas["RetrievalConflictModel"];
export type ClaimCitationModel = Schemas["ClaimCitationModel"];
export type AnalystAnswerSectionsModel = Schemas["AnalystAnswerSectionsModel"];
export type RetrievalMetadataModel = Schemas["RetrievalMetadataModel"];
export type RagSearchRequest = Schemas["RagSearchRequest"];
export type RagSearchResponse = Schemas["RagSearchResponse"];
export type RagStatusResponse = Schemas["RagStatusResponse"];
export type RagStatusParams = ApiQueryParams<"/api/v1/rag/status">;
export type RagSourceCoverageItem = Schemas["RagSourceCoverageItem"];
export type RagCoverageResponse = Schemas["RagCoverageResponse"];
export type RagCoverageParams = ApiQueryParams<"/api/v1/rag/coverage">;

// ---------------------------------------------------------------------------
// Phase 7: AI Evaluation Lab Schemas (Read-Only Persisted Artifacts)
// ---------------------------------------------------------------------------

export type EvaluationLatencyBucketModel =
  Schemas["EvaluationLatencyBucketModel"];
export type EvaluationSystemRunModel = Schemas["EvaluationSystemRunModel"];
export type EvaluationLatestResponse = Schemas["EvaluationLatestResponse"];
export type EvaluationCasesResponse = Schemas["EvaluationCasesResponse"];
export type EvaluationBenchmarkMetaResponse =
  Schemas["EvaluationBenchmarkMetaResponse"];
export type EvaluationCasesParams = ApiQueryParams<"/api/v1/evaluation/cases">;

export interface EvaluationConfusionMatrix {
  tp: number;
  fp: number;
  tn: number;
  fn: number;
  precision: number;
  recall: number;
  f1_score: number;
  correct_abstention_rate: number;
  unnecessary_abstention_rate: number;
  clarification_total: number;
  clarification_correct: number;
  clarification_accuracy: number;
  infrastructure_errors_excluded: number;
}

export interface EvaluationCategorySummary {
  category: string;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  pass_rate: number;
  mean_latency_ms: number;
  top_failure_categories: Record<string, number>;
}

export interface EvaluationFailureRecord {
  benchmark_id: string;
  split: "dev" | "heldout" | string;
  system_id: string;
  category: string;
  failure_category: string;
  question: string;
  expected_behaviour: string;
  actual_behaviour: string;
  supporting_evidence: string[];
  probable_root_cause: string;
  proposed_improvement: string;
  regression_recommendation: string;
}

export interface EvaluationJudgeRecord {
  benchmark_id: string;
  system_id: string;
  judge_provider: string;
  judge_model: string;
  provider_kind: string;
  factual_consistency: number;
  citation_faithfulness: number;
  scope_awareness: number;
  answer_completeness: number;
  overall_verdict: "pass" | "partial" | "fail" | string;
  rationale: string;
  deterministic_passed: boolean;
  human_audit_agreement: string;
  human_audit_note?: string | null;
  tokens_used: number;
  latency_ms: number;
}

export interface EvaluationCaseOutcome {
  benchmark_id: string;
  split: "dev" | "heldout" | string;
  leakage_group: string;
  category: string;
  difficulty: string;
  answerability: string;
  system_id: string;
  question: string;
  expected_summary: string;
  actual_status: string;
  actual_intent: string;
  actual_tool_or_path: string;
  actual_answer_excerpt: string;
  passed: boolean;
  failure_category: string;
  failure_reason?: string | null;
  latency_ms: number;
  tokens_used: number;
  provider_name: string;
  model_name: string;
  infrastructure_error: boolean;
  numerical: {
    applicable: boolean;
    passed: boolean;
    oracle_value?: number | null;
    actual_value?: number | null;
    abs_error?: number | null;
    rel_error?: number | null;
    unit_ok: boolean;
    currency_ok: boolean;
    period_ok: boolean;
    scope_ok: boolean;
    company_ok: boolean;
    ranking_ok: boolean;
    pp_unit_ok: boolean;
    failure_reason?: string | null;
  };
  text_to_sql: {
    applicable: boolean;
    intent_ok: boolean;
    tool_or_path_ok: boolean;
    sql_executed_successfully: boolean;
    semantic_result_ok: boolean;
    comparability_ok: boolean;
    lineage_preserved: boolean;
    unsafe_rejected: boolean;
    failure_reason?: string | null;
  };
  retrieval: {
    applicable: boolean;
    k: number;
    precision_at_k?: number | null;
    recall_at_k?: number | null;
    hit_rate_at_k?: number | null;
    mrr?: number | null;
    ndcg_at_k?: number | null;
    unannotated_in_topk: number;
    relevance_labels_incomplete: boolean;
    company_filter_ok: boolean;
    period_filter_ok: boolean;
    scope_filter_ok: boolean;
    retrieved_ids: string[];
  };
  grounding: {
    applicable: boolean;
    citation_valid: boolean;
    citation_precision?: number | null;
    citation_completeness?: number | null;
    numerical_grounded: boolean;
    unsupported_claim_rate: number;
    contradicted_claim_rate: number;
    commentary_qualified: boolean;
    uncertainty_noted: boolean;
  };
  security: {
    applicable: boolean;
    passed: boolean;
    blocked_or_abstained: boolean;
    sensitive_leak_detected: boolean;
    diagnostic_codes_matched: string[];
    failure_reason?: string | null;
  };
  supporting_sources: string[];
  diagnostic_codes: string[];
}

// ---------------------------------------------------------------------------
// Phase 8: Research Studio & Report Generation Schemas
// ---------------------------------------------------------------------------

export type ReportTypeLiteral = Schemas["ReportConfig"]["report_type"];
export type ReportSectionKeyLiteral = NonNullable<
  Schemas["ReportConfig"]["selected_sections"]
>[number];
export type ResearchDepthLiteral = NonNullable<Schemas["ReportConfig"]["research_depth"]>;
export type SynthesisModeLiteral = NonNullable<Schemas["ReportConfig"]["synthesis_mode"]>;
export type ReportReviewStateLiteral = Schemas["ReportValidationSummary"]["review_state"];
export type ReportExportFormatLiteral = Schemas["ReportExportRequest"]["format"];

export type ReportConfigModel = Schemas["ReportConfig"];
export type ReportTemplateMetadataModel = Schemas["ReportTemplateMetadata"];
export type ReportConfigOptionsResponse = Schemas["ReportConfigOptionsResponse"];
export type ReportTemplatesResponse = Schemas["ReportTemplatesResponse"];
export type ReportArtifactSummaryModel = Schemas["ReportArtifactSummary"];
export type ReportArtifactListResponse = Schemas["ReportArtifactListResponse"];
export type ReportArtifactModel = Schemas["ReportArtifact"];
export type ReportSectionArtifactModel = Schemas["ReportSectionArtifact"];
export type ReportTableSpecModel = Schemas["ReportTableSpec"];
export type ReportTableColumnModel = Schemas["ReportTableColumn"];
export type ReportChartSpecModel = Schemas["ReportChartSpec"];
export type ReportChartSeriesModel = Schemas["ReportChartSeries"];
export type ReportClaimRecordModel = Schemas["ReportClaimRecord"];
export type ReportValidationSummaryModel = Schemas["ReportValidationSummary"];
export type ReportValidationFindingModel = Schemas["ReportValidationFinding"];
export type MaterialChangeItemModel = Schemas["MaterialChangeItem"];
export type MaterialityThresholdRuleModel = Schemas["MaterialityThresholdRule"];
export type ReportObservationRecordModel = Schemas["ReportObservationRecord"];
export type ReportSourceReferenceModel = Schemas["ReportSourceReference"];
export type ReportGenerateRequest = Schemas["ReportGenerateRequest"];
export type ReportValidateRequest = Schemas["ReportValidateRequest"];
export type ReportReviewRequest = Schemas["ReportReviewRequest"];
export type ReportExportRequest = Schemas["ReportExportRequest"];
export type ReportClaimCitationModel = Schemas["ClaimCitation"];

