"use client";

import { Suspense, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "next/navigation";
import {
  AlertCircle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Cpu,
  Database,
  FileSearch,
  Send,
  ShieldCheck,
  Terminal,
  Trash2,
} from "lucide-react";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AnalystAnswerCard } from "@/components/analyst/AnalystAnswerCard";
import { RagSearchTab } from "@/components/analyst/RagSearchTab";
import { postAnalystAsk, QuantourApiError } from "@/lib/api/client";
import {
  useAnalystCatalog,
  useAnalystStatus,
  useAnalystSuggestions,
  useDatasetMeta,
  useRagStatus,
} from "@/lib/api/queries";
import type { AnalystAskRequest, AnalystAskResponse } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useGlobalFilters } from "@/lib/filters";

interface ConversationTurn {
  id: string;
  question: string;
  response?: AnalystAskResponse;
  error?: {
    message: string;
    code: string;
    statusCode: number;
  };
}

function AnalystWorkspaceInner() {
  const searchParams = useSearchParams();
  const { industryId, periodId, scopeGroup } = useGlobalFilters();

  const { data: statusData } = useAnalystStatus();
  const { data: ragStatusData } = useRagStatus({ industry_id: industryId });
  const { data: suggestionsData, isLoading: suggestionsLoading } =
    useAnalystSuggestions({ industry_id: industryId });
  const { data: catalogData } = useAnalystCatalog();
  const { data: datasetMeta } = useDatasetMeta();

  const [questionInput, setQuestionInput] = useState("");
  const [applyContextHint, setApplyContextHint] = useState(false);
  const [ragMode, setRagMode] =
    useState<NonNullable<AnalystAskRequest["rag_mode"]>>("auto");
  const [showCatalogPanel, setShowCatalogPanel] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [turns, setTurns] = useState<ConversationTurn[]>([]);
  const activeAbortRef = useRef<AbortController | null>(null);
  const seededQueryRef = useRef(false);

  const submitQuestion = useCallback(
    async (rawQuestion: string) => {
      const clean = rawQuestion.trim();
      if (!clean || isSubmitting) return;

      const turnId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setTurns((prev) => [...prev, { id: turnId, question: clean }]);
      setQuestionInput("");
      setIsSubmitting(true);

      const controller = new AbortController();
      activeAbortRef.current = controller;
      const timeoutHandle = setTimeout(() => controller.abort(), 20000);

      try {
        const res = await postAnalystAsk(
          {
            question: clean,
            industry_id: industryId,
            preferred_scope_group: applyContextHint ? scopeGroup : null,
            preferred_period_id: applyContextHint ? periodId : null,
            rag_mode: ragMode,
          },
          controller.signal,
        );
        setTurns((prev) =>
          prev.map((t) => (t.id === turnId ? { ...t, response: res } : t)),
        );
      } catch (err) {
        const apiErr =
          err instanceof QuantourApiError
            ? {
                message: err.message,
                code: err.code,
                statusCode: err.statusCode,
              }
            : err instanceof DOMException && err.name === "AbortError"
              ? {
                  message: "Request timed out or was cancelled before completion.",
                  code: "CLIENT_TIMEOUT",
                  statusCode: 504,
                }
              : {
                  message:
                    err instanceof Error
                      ? err.message
                      : "Unexpected network failure calling /api/v1/analyst/ask.",
                  code: "NETWORK_ERROR",
                  statusCode: 500,
                };
        setTurns((prev) =>
          prev.map((t) => (t.id === turnId ? { ...t, error: apiErr } : t)),
        );
      } finally {
        clearTimeout(timeoutHandle);
        activeAbortRef.current = null;
        setIsSubmitting(false);
      }
    },
    [applyContextHint, industryId, isSubmitting, periodId, ragMode, scopeGroup],
  );

  // Support deep link ?q=... once on mount
  useEffect(() => {
    const initialQ = searchParams.get("q")?.trim();
    if (initialQ && !seededQueryRef.current) {
      seededQueryRef.current = true;
      void submitQuestion(initialQ);
    }
  }, [searchParams, submitQuestion]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitQuestion(questionInput);
  };

  const handleCancel = () => {
    activeAbortRef.current?.abort();
  };

  const isDeterministicFallback = statusData ? !statusData.llm_enabled : false;

  return (
    <div className="space-y-4">
      {/* Header & Dataset Freshness / Provider Telemetry */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#E2E8F0] pb-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Terminal className="size-4 text-[#1D4ED8]" />
            <h1 className="text-lg font-semibold tracking-tight text-[#0F172A]">
              AI Research Analyst, Constrained SQL & Document Intelligence
            </h1>
            <Badge variant="outline" className="font-mono text-[10px]">
              Phases 5–6
            </Badge>
          </div>
          <p className="text-xs text-[#475569]">
            Ask quantitative or qualitative questions routed across audited Phase 3 tools, AST-validated
            DuckDB SQL views, and Hybrid BM25 + FAISS document retrieval with page citations.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {datasetMeta ? (
            <Badge variant="outline" className="gap-1.5 bg-white font-mono text-[11px]">
              <Database className="size-3 text-[#0F766E]" />
              <span>
                Dataset v:{datasetMeta.dataset_version} · {datasetMeta.counts.observations_valid}/
                {datasetMeta.counts.observations_total} valid · Modified{" "}
                {formatDate(datasetMeta.db_modified_at)}
              </span>
            </Badge>
          ) : null}

          {ragStatusData ? (
            <Badge
              variant={
                ragStatusData.status === "ready"
                  ? "success"
                  : ragStatusData.status === "degraded_bm25_only"
                    ? "warning"
                    : "destructive"
              }
              className="gap-1.5 font-mono text-[11px]"
              data-testid="rag-status-badge"
            >
              <FileSearch className="size-3" />
              <span>
                {ragStatusData.status === "ready"
                  ? `RAG ${ragStatusData.active_retrieval_mode} · ${ragStatusData.chunk_count} chunks · ${ragStatusData.embedding_model_id ?? ""}`
                  : ragStatusData.status === "degraded_bm25_only"
                    ? `RAG BM25 Fallback · ${ragStatusData.chunk_count} chunks`
                    : "RAG Index Unavailable"}
              </span>
            </Badge>
          ) : null}

          {statusData ? (
            <Badge
              variant={statusData.llm_enabled ? "primary" : "secondary"}
              className="gap-1.5 font-mono text-[11px]"
              data-testid="analyst-provider-badge"
            >
              <Cpu className="size-3" />
              <span>
                {statusData.llm_enabled
                  ? `${statusData.active_provider} (${statusData.active_model})`
                  : "Deterministic Non-LLM Fallback Active"}
              </span>
            </Badge>
          ) : null}

          {statusData ? (
            <Badge variant="outline" className="gap-1 bg-white font-mono text-[11px]">
              <ShieldCheck className="size-3 text-emerald-600" />
              <span>
                Read-Only · LIMIT ≤ {statusData.sql_max_rows} · {statusData.rpm_remaining}/
                {statusData.rate_limit_rpm} RPM
              </span>
            </Badge>
          ) : null}
        </div>
      </div>

      {/* Provider Unavailable / Fallback Transparency Notice */}
      {isDeterministicFallback ? (
        <StateBanner
          variant="empty"
          title="Deterministic Research Mode Active (No External LLM Key Configured)"
          message="All verified Phase 3 analytical tools, scope-comparability guards, clarification flows, AST-validated DuckDB SQL queries, and Hybrid BM25+FAISS document citations remain 100% operational with zero API charges."
        />
      ) : null}

      <Tabs defaultValue="analyst">
        <TabsList>
          <TabsTrigger value="analyst" data-testid="tab-analyst-research">
            <Terminal className="size-3.5" />
            Research Analyst (SQL + Hybrid RAG)
          </TabsTrigger>
          <TabsTrigger value="documents" data-testid="tab-document-search">
            <FileSearch className="size-3.5" />
            Document Passage Search & Coverage
          </TabsTrigger>
        </TabsList>

        <TabsContent value="analyst" className="space-y-4">
      {/* Schema Grounding Drawer Toggle & Query Input Box */}
      <Card className="border-[#E2E8F0] bg-white shadow-none">
        <CardHeader className="pb-2 pt-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-xs font-semibold uppercase tracking-wider text-[#475569]">
              Ask a Financial Research Question
            </CardTitle>
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] text-[#475569]">RAG:</span>
                <Select
                  value={ragMode}
                  onValueChange={(val) =>
                    setRagMode(val as NonNullable<AnalystAskRequest["rag_mode"]>)
                  }
                >
                  <SelectTrigger size="sm" aria-label="Analyst RAG mode">
                    <SelectValue placeholder="Auto" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="auto">Auto (Hybrid)</SelectItem>
                    <SelectItem value="bm25_only">BM25 Only</SelectItem>
                    <SelectItem value="vector_only">Vector Only</SelectItem>
                    <SelectItem value="disabled">Disabled</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <label className="flex cursor-pointer items-center gap-1.5 text-xs text-[#475569]">
                <input
                  type="checkbox"
                  checked={applyContextHint}
                  onChange={(e) => setApplyContextHint(e.target.checked)}
                  className="size-3.5 rounded border-[#CBD5E1] accent-[#1D4ED8]"
                />
                <span>
                  Use TopBar filter hint ({periodId}, {scopeGroup})
                </span>
              </label>

              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={() => setShowCatalogPanel((prev) => !prev)}
              >
                <BookOpen className="mr-1.5 size-3.5 text-[#1D4ED8]" />
                Semantic Catalog ({catalogData?.approved_views.length ?? 7} Views)
                {showCatalogPanel ? (
                  <ChevronUp className="ml-1 size-3.5" />
                ) : (
                  <ChevronDown className="ml-1 size-3.5" />
                )}
              </Button>
            </div>
          </div>
        </CardHeader>

        <CardContent className="space-y-3 pb-4">
          <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row">
            <Input
              value={questionInput}
              onChange={(e) => setQuestionInput(e.target.value)}
              placeholder="e.g., Compare India operating revenue of Jio, Airtel, and Vi in Q2 FY27"
              aria-label="Financial research question"
              disabled={isSubmitting}
              className="h-10 flex-1 border-[#CBD5E1] bg-[#F8FAFC] text-sm focus-visible:bg-white"
              data-testid="analyst-question-input"
            />
            <div className="flex items-center gap-2">
              {isSubmitting ? (
                <Button
                  type="button"
                  variant="outline"
                  onClick={handleCancel}
                  className="h-10 px-4 text-xs"
                >
                  Cancel
                </Button>
              ) : null}
              <Button
                type="submit"
                disabled={isSubmitting || questionInput.trim().length === 0}
                className="h-10 bg-[#0F172A] px-5 text-xs font-medium text-white hover:bg-[#1E293B]"
                data-testid="analyst-submit-btn"
              >
                <Send className="mr-1.5 size-3.5" />
                {isSubmitting ? "Running..." : "Analyze"}
              </Button>
              {turns.length > 0 ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setTurns([])}
                  title="Clear session conversation history"
                  className="h-10 px-2.5 text-xs text-[#64748B]"
                >
                  <Trash2 className="size-3.5" />
                </Button>
              ) : null}
            </div>
          </form>

          {/* Compact Collapsible Semantic Catalog Viewer */}
          {showCatalogPanel && catalogData ? (
            <div
              className="grid gap-3 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs md:grid-cols-3"
              data-testid="analyst-semantic-catalog"
            >
              <div>
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Approved DuckDB Views
                </div>
                <ul className="space-y-1 font-mono text-[11px] text-[#0F172A]">
                  {catalogData.approved_views.map((v) => (
                    <li key={String(v.view_name)}>{String(v.view_name)}</li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Canonical Metrics
                </div>
                <ul className="space-y-1 text-[11px] text-[#334155]">
                  {catalogData.metrics.map((m) => (
                    <li key={String(m.metric_id)}>
                      <span className="font-mono font-medium text-[#0F172A]">
                        {String(m.metric_id)}
                      </span>{" "}
                      ({String(m.canonical_unit)} · {String(m.aggregation_method)})
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Scope Comparability Guardrails
                </div>
                <ul className="list-disc space-y-1 pl-4 text-[11px] text-[#475569]">
                  {catalogData.comparability_constraints.slice(0, 4).map((rule) => (
                    <li key={rule}>{rule}</li>
                  ))}
                </ul>
              </div>
            </div>
          ) : null}

          {/* Suggested Analytical Questions */}
          <div className="space-y-1.5">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
              Suggested Verified Prompts
            </div>
            {suggestionsLoading ? (
              <LoadingBlock title="Loading analytical prompt library…" rows={2} />
            ) : (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {(suggestionsData?.items ?? []).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    disabled={isSubmitting}
                    onClick={() => void submitQuestion(item.question)}
                    className="group rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-2.5 text-left transition-colors hover:border-[#1D4ED8] hover:bg-white disabled:opacity-50"
                    data-testid={`suggestion-${item.id}`}
                  >
                    <div className="mb-1 flex items-center justify-between gap-1">
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-[#1D4ED8]">
                        {item.category}
                      </span>
                    </div>
                    <div className="line-clamp-2 text-xs font-medium text-[#0F172A] group-hover:text-[#1D4ED8]">
                      {item.question}
                    </div>
                    <div className="mt-1 line-clamp-1 font-mono text-[10px] text-[#64748B]">
                      {item.expected_path}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Session Conversation Thread */}
      <div className="space-y-4">
        {turns.length === 0 ? (
          <Card className="border-dashed border-[#CBD5E1] bg-white/70 shadow-none">
            <CardContent className="flex flex-col items-center justify-center py-10 text-center">
              <Terminal className="mb-2 size-6 text-[#64748B]" />
              <p className="text-sm font-medium text-[#0F172A]">
                Ready for evidence-backed industry research
              </p>
              <p className="mt-1 max-w-xl text-xs text-[#64748B]">
                Select any suggested prompt above or ask about Indian Telecom KPIs, peer rankings,
                ARPU-subscriber revenue decomposition, Ind AS 116 vs Cash EBITDA, TRAI market share,
                or quarantined coverage observations.
              </p>
            </CardContent>
          </Card>
        ) : (
          turns.map((turn) => (
            <div key={turn.id}>
              {turn.response ? (
                <AnalystAnswerCard
                  response={turn.response}
                  onSelectClarification={(q) => void submitQuestion(q)}
                />
              ) : turn.error ? (
                <Card className="border-rose-200 bg-rose-50/40 shadow-none">
                  <CardContent className="flex items-start gap-3 p-4">
                    <AlertCircle className="mt-0.5 size-4 shrink-0 text-rose-600" />
                    <div className="space-y-1 text-xs">
                      <div className="font-semibold text-rose-900">
                        {turn.error.code} (HTTP {turn.error.statusCode}) — {turn.question}
                      </div>
                      <p className="text-rose-800">{turn.error.message}</p>
                    </div>
                  </CardContent>
                </Card>
              ) : (
                <LoadingBlock
                  title={`Analyzing "${turn.question}" against read-only DuckDB & indexed filings…`}
                  rows={4}
                />
              )}
            </div>
          ))
        )}
      </div>
        </TabsContent>

        <TabsContent value="documents">
          <RagSearchTab industryId={industryId} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function AnalystPage() {
  return (
    <Suspense fallback={<LoadingBlock title="Initializing AI Research Analyst…" rows={5} />}>
      <AnalystWorkspaceInner />
    </Suspense>
  );
}
