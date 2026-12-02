import type { BadgeProps } from "@/components/ui/badge";

export function formatPct(
  value: number | null | undefined,
  digits = 1,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatScore(
  value: number | null | undefined,
  digits = 3,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  return value.toFixed(digits);
}

export function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  if (value < 1) {
    return `${value.toFixed(2)} ms`;
  }
  if (value < 100) {
    return `${value.toFixed(1)} ms`;
  }
  return `${Math.round(value)} ms`;
}

export function providerKindBadge(kind: string): {
  label: string;
  variant: NonNullable<BadgeProps["variant"]>;
} {
  switch (kind) {
    case "mock_llm_simulation":
      return { label: "Mock LLM Simulation", variant: "warning" };
    case "live_llm":
      return { label: "Live LLM", variant: "primary" };
    case "local_retrieval":
      return { label: "Local BM25/FAISS", variant: "secondary" };
    case "deterministic_engine":
    default:
      return { label: "Deterministic Engine", variant: "success" };
  }
}

const CATEGORY_LABELS: Record<string, string> = {
  historical_lookup: "Historical Lookup",
  growth_qoq_yoy: "QoQ / YoY Growth",
  financial_formula: "Financial Formula",
  peer_benchmarking_ranking: "Peer Ranking & Benchmarks",
  market_share_hhi: "Market Share & HHI",
  scope_incompatibility: "Scope Incompatibility",
  missing_period_data: "Missing Period Data",
  text_to_sql_routing: "Text-to-SQL Routing",
  document_retrieval: "Document Retrieval",
  management_commentary: "Management Commentary",
  hybrid_sql_rag: "Hybrid SQL + RAG",
  ambiguity_clarification: "Ambiguity Clarification",
  unsupported_request: "Unsupported Request",
  security_adversarial: "Adversarial Security",
};

export function formatCategoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category.replace(/_/g, " ");
}

const FAILURE_LABELS: Record<string, string> = {
  none: "Passed",
  intent_classification_error: "Intent Classification Error",
  entity_or_metric_resolution_error: "Entity / Metric Resolution",
  period_or_scope_mismatch: "Period / Scope Mismatch",
  sql_generation_failure: "SQL Generation Failure",
  financial_calculation_failure: "Financial Calculation Failure",
  retrieval_miss: "Retrieval Miss",
  evidence_ranking_error: "Evidence Ranking Error",
  citation_mismatch: "Citation Mismatch",
  unsupported_claim: "Unsupported Claim",
  incorrect_abstention: "Incorrect Abstention",
  provider_timeout: "Provider Timeout",
  resource_limit_failure: "Resource Limit Failure",
  infrastructure_error: "Infrastructure Error",
  security_guard_failure: "Security Guard Failure",
};

export function formatFailureLabel(failureCategory: string): string {
  return FAILURE_LABELS[failureCategory] ?? failureCategory.replace(/_/g, " ");
}
