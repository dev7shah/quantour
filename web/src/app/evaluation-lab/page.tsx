"use client";

import { useMemo, useState } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  Cpu,
  FlaskConical,
  Lock,
  Search,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { KpiCard } from "@/components/common/KpiCard";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
import { CaseInspectorDrawer } from "@/components/evaluation/CaseInspectorDrawer";
import { ConfusionMatrixCard } from "@/components/evaluation/ConfusionMatrixCard";
import {
  formatCategoryLabel,
  formatFailureLabel,
  formatMs,
  formatPct,
  formatScore,
  providerKindBadge,
} from "@/components/evaluation/evalFormatters";
import {
  CategoryAccuracyChart,
  LatencyHistogramChart,
  PassRateAblationChart,
  RetrievalComparisonChart,
} from "@/components/evaluation/EvaluationCharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  useEvaluationBenchmarkMeta,
  useEvaluationCases,
  useEvaluationLatest,
} from "@/lib/api/queries";
import { useGlobalFilters } from "@/lib/filters";
import type {
  EvaluationCaseOutcome,
  EvaluationConfusionMatrix,
  EvaluationFailureRecord,
  EvaluationJudgeRecord,
  EvaluationSystemRunModel,
} from "@/lib/api/types";

export default function EvaluationLabPage() {
  const { industryId } = useGlobalFilters();
  const latestQuery = useEvaluationLatest(industryId);
  const benchmarkMetaQuery = useEvaluationBenchmarkMeta(industryId);

  const latest = latestQuery.data;
  const benchmarkMeta = benchmarkMetaQuery.data;
  const runs = useMemo(() => latest?.runs ?? [], [latest?.runs]);

  const [selectedSystemId, setSelectedSystemId] = useState<string>("full_sql_rag");
  const activeSystem: EvaluationSystemRunModel | null = useMemo(() => {
    if (runs.length === 0) return null;
    return (
      runs.find((r) => r.system_id === selectedSystemId) ??
      runs.find((r) => r.system_id === "full_sql_rag") ??
      runs[0] ??
      null
    );
  }, [runs, selectedSystemId]);

  const [activeTab, setActiveTab] = useState<string>("overview");
  const [caseSystemFilter, setCaseSystemFilter] = useState<string>("all");
  const [caseSplitFilter, setCaseSplitFilter] = useState<string>("all");
  const [caseCategoryFilter, setCaseCategoryFilter] = useState<string>("all");
  const [caseOutcomeFilter, setCaseOutcomeFilter] = useState<string>("all");
  const [caseFailureFilter, setCaseFailureFilter] = useState<string>("all");
  const [caseSearchText, setCaseSearchText] = useState<string>("");

  const casesParams = useMemo(
    () => ({
      industry_id: industryId,
      system_id: caseSystemFilter === "all" ? undefined : caseSystemFilter,
      split: caseSplitFilter === "all" ? undefined : caseSplitFilter,
      category: caseCategoryFilter === "all" ? undefined : caseCategoryFilter,
      passed:
        caseOutcomeFilter === "all"
          ? undefined
          : caseOutcomeFilter === "passed",
      failure_category:
        caseFailureFilter === "all" ? undefined : caseFailureFilter,
      search: caseSearchText.trim() || undefined,
      limit: 500,
      offset: 0,
    }),
    [
      industryId,
      caseSystemFilter,
      caseSplitFilter,
      caseCategoryFilter,
      caseOutcomeFilter,
      caseFailureFilter,
      caseSearchText,
    ],
  );

  const casesQuery = useEvaluationCases(casesParams, {
    enabled: Boolean(latest?.evaluated),
  });

  const caseRows = useMemo(
    () => (casesQuery.data?.items ?? []) as unknown as EvaluationCaseOutcome[],
    [casesQuery.data?.items],
  );

  const failures = useMemo(
    () => (latest?.failures ?? []) as unknown as EvaluationFailureRecord[],
    [latest?.failures],
  );

  const judgeSample = useMemo(
    () => (latest?.judge_sample ?? []) as unknown as EvaluationJudgeRecord[],
    [latest?.judge_sample],
  );

  const [inspectedOutcome, setInspectedOutcome] =
    useState<EvaluationCaseOutcome | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [showAllFailures, setShowAllFailures] = useState(false);

  const failureMap = useMemo(() => {
    const map = new Map<string, EvaluationFailureRecord>();
    for (const f of failures) {
      map.set(`${f.system_id}::${f.benchmark_id}`, f);
    }
    return map;
  }, [failures]);

  const judgeMap = useMemo(() => {
    const map = new Map<string, EvaluationJudgeRecord>();
    for (const j of judgeSample) {
      map.set(`${j.system_id}::${j.benchmark_id}`, j);
    }
    return map;
  }, [judgeSample]);

  const allCategories = useMemo(() => {
    const keys = Object.keys(benchmarkMeta?.category_counts ?? {});
    if (keys.length > 0) return keys.sort();
    return Array.from(
      new Set(
        runs.flatMap((r) =>
          (r.category_breakdown ?? []).map((c) => String(c.category)),
        ),
      ),
    ).sort();
  }, [benchmarkMeta?.category_counts, runs]);

  const allFailureCategories = useMemo(() => {
    const set = new Set<string>();
    for (const f of failures) {
      set.add(f.failure_category);
    }
    return Array.from(set).sort();
  }, [failures]);

  const caseColumns = useMemo<ColumnDef<EvaluationCaseOutcome>[]>(
    () => [
      {
        accessorKey: "benchmark_id",
        header: "Case ID",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#0F172A]">
            {row.original.benchmark_id}
          </span>
        ),
      },
      {
        accessorKey: "system_id",
        header: "System",
        cell: ({ row }) => (
          <Badge variant="secondary" className="font-mono text-[10px]">
            {row.original.system_id}
          </Badge>
        ),
      },
      {
        accessorKey: "split",
        header: "Split",
        cell: ({ row }) => (
          <Badge
            variant={row.original.split === "heldout" ? "warning" : "primary"}
            className="text-[10px]"
          >
            {row.original.split}
          </Badge>
        ),
      },
      {
        accessorKey: "category",
        header: "Category",
        cell: ({ row }) => (
          <span className="text-xs text-[#334155]">
            {formatCategoryLabel(row.original.category)}
          </span>
        ),
      },
      {
        accessorKey: "question",
        header: "Question",
        cell: ({ row }) => (
          <span className="line-clamp-2 max-w-[340px] text-xs text-[#0F172A]">
            {row.original.question}
          </span>
        ),
      },
      {
        accessorKey: "passed",
        header: "Result",
        cell: ({ row }) => (
          <Badge
            variant={row.original.passed ? "success" : "destructive"}
            className="text-[10px]"
          >
            {row.original.passed
              ? "Pass"
              : formatFailureLabel(row.original.failure_category)}
          </Badge>
        ),
      },
      {
        accessorKey: "latency_ms",
        header: "Latency",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#475569]">
            {formatMs(row.original.latency_ms)}
          </span>
        ),
      },
    ],
    [],
  );

  const openCaseByKey = (systemId: string, benchmarkId: string) => {
    const match = caseRows.find(
      (c) => c.system_id === systemId && c.benchmark_id === benchmarkId,
    );
    if (match) {
      setInspectedOutcome(match);
      setDrawerOpen(true);
    } else {
      setCaseSystemFilter(systemId);
      setCaseSearchText(benchmarkId);
      setActiveTab("cases");
    }
  };

  if (latestQuery.isPending) {
    return (
      <div className="space-y-4">
        <LoadingBlock
          title="Loading persisted Phase 7 Evaluation Lab artifacts…"
          rows={6}
        />
      </div>
    );
  }

  if (latestQuery.isError) {
    return (
      <StateBanner
        variant="error"
        title="Unable to Load Evaluation Lab Data"
        message={
          latestQuery.error?.message ??
          "Failed to query /api/v1/evaluation/latest."
        }
        code={latestQuery.error?.code ?? "EVALUATION_FETCH_ERROR"}
        actionLabel="Retry"
        onAction={() => {
          void latestQuery.refetch();
        }}
      />
    );
  }

  const liveStatus = (latest?.live_provider_status ?? {}) as Record<
    string,
    { configured?: boolean; evaluated?: boolean; note?: string } | undefined
  >;
  const liveEnabled = Boolean(
    liveStatus.gemini?.evaluated || liveStatus.groq?.evaluated,
  );
  const liveNoteText =
    liveStatus.gemini?.note ??
    liveStatus.groq?.note ??
    "Live Gemini/Groq API evaluation requires server-side API keys and was not run in this environment; mocked paths are tagged explicitly and never presented as live LLM metrics.";
  const fullRun =
    runs.find((r) => r.system_id === "full_sql_rag") ?? activeSystem;
  const hybridRun = runs.find((r) => r.system_id === "rag_hybrid");
  const focusCm = (activeSystem?.confusion_matrix ??
    {}) as unknown as EvaluationConfusionMatrix;

  return (
    <div className="space-y-4">
      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-[#E2E8F0] bg-white px-4 py-3.5">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <FlaskConical className="size-4 text-[#1D4ED8]" />
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              AI Evaluation Lab & Reliability Benchmarks
            </h1>
            <Badge variant="primary" className="text-[10px]">
              Read-Only Persisted Artifacts
            </Badge>
            {latest?.evaluated && latest?.leakage_groups_disjoint ? (
              <Badge variant="success" className="text-[10px]">
                <Lock className="size-3" />
                Dev / Held-Out Leakage Disjoint
              </Badge>
            ) : null}
          </div>
          <p className="text-xs text-[#475569]">
            Independent benchmarking across SQL, hybrid retrieval, citations, answerability
            abstention gates, prompt-injection security, and failure root-cause inspection.
          </p>
        </div>

        {latest?.evaluated ? (
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-[#334155]">
            <Badge variant="outline" className="font-mono text-[10px]">
              exp={latest.experiment_id}
            </Badge>
            <Badge variant="secondary" className="font-mono text-[10px]">
              bench={latest.benchmark_version}
            </Badge>
            <Badge variant="secondary" className="font-mono text-[10px]">
              data={latest.dataset_version}
            </Badge>
            <Badge variant="secondary" className="font-mono text-[10px]">
              index={latest.index_version}
            </Badge>
          </div>
        ) : null}
      </div>

      {/* Explicit Not-Evaluated Fallback State (R12/R13) */}
      {!latest?.evaluated || latest.status === "not_evaluated" ? (
        <div className="space-y-4">
          <StateBanner
            variant="empty"
            title="Evaluation Artifacts Not Generated Yet"
            message={
              latest?.message ??
              `No persisted ${industryId} evaluation artifact was found. This read-only endpoint never launches live LLM benchmark sweeps on HTTP requests. Generate sanitized results locally via \`.venv/bin/quantour evaluate --industry ${industryId} --split all\`.`
            }
            code="NOT_EVALUATED"
          />
          {benchmarkMeta?.available ? (
            <Card>
              <CardHeader>
                <CardTitle>Golden Benchmark Dataset Available</CardTitle>
                <CardDescription>
                  Benchmark version {benchmarkMeta.benchmark_version} ·{" "}
                  {benchmarkMeta.total_cases} verified cases (dev=
                  {benchmarkMeta.split_counts?.dev ?? 0}, heldout=
                  {benchmarkMeta.split_counts?.heldout ?? 0})
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap gap-1.5">
                {Object.entries(benchmarkMeta.category_counts ?? {}).map(
                  ([cat, cnt]) => (
                    <Badge key={cat} variant="secondary" className="text-[11px]">
                      {formatCategoryLabel(cat)}: {cnt}
                    </Badge>
                  ),
                )}
              </CardContent>
            </Card>
          ) : null}
        </div>
      ) : (
        <>
          {/* Live vs Mock Provider Transparency Notice */}
          <div className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-950">
            <div className="flex items-start gap-2">
              <Cpu className="mt-0.5 size-4 shrink-0 text-amber-700" />
              <div className="space-y-0.5">
                <div className="font-semibold">
                  Provider Mode Disclosure:{" "}
                  {liveEnabled
                    ? "Live LLM provider active during evaluation"
                    : "Deterministic Engine & Local BM25/FAISS active; LLM-No-Tools & Judge executed under mock_llm_simulation"}
                </div>
                <div className="text-[11px] text-amber-900">
                  {liveNoteText}
                </div>
              </div>
            </div>
            <div className="flex items-center gap-1.5 font-mono text-[11px]">
              <Terminal className="size-3.5 text-amber-800" />
              <span>
                dev={latest.split_counts?.dev ?? 0} · heldout=
                {latest.split_counts?.heldout ?? 0} · total=
                {latest.total_benchmark_cases}
              </span>
            </div>
          </div>

          {/* KPI Scorecard Row */}
          {activeSystem ? (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <KpiCard
                label={`Overall Pass (${activeSystem.system_id})`}
                value={formatPct(activeSystem.overall_pass_rate)}
                badge={providerKindBadge(activeSystem.provider_kind).label}
                badgeVariant={providerKindBadge(activeSystem.provider_kind).variant}
                delta={`Dev ${formatPct(activeSystem.dev_pass_rate)} · Held-Out ${formatPct(activeSystem.heldout_pass_rate)}`}
                deltaTone={
                  (activeSystem.heldout_pass_rate ?? 0) >= 0.8
                    ? "positive"
                    : "neutral"
                }
                subtext={`${activeSystem.total_cases} cases evaluated (${activeSystem.dev_cases} dev / ${activeSystem.heldout_cases} heldout)`}
              />
              <KpiCard
                label="Numerical & SQL Semantics"
                value={formatPct(
                  activeSystem.numerical_correctness ??
                    fullRun?.numerical_correctness,
                )}
                badge={
                  activeSystem.numerical_applicable > 0
                    ? "Tolerance + Scope + Period"
                    : "full_sql_rag Reference"
                }
                badgeVariant="primary"
                delta={`SQL Semantic: ${formatPct(
                  activeSystem.sql_semantic_correctness ??
                    fullRun?.sql_semantic_correctness,
                )}`}
                deltaTone="positive"
                subtext={`Enforces +/-0.5% numeric tolerance, scope compatibility, unit parity & pp vs % checks (${activeSystem.numerical_applicable || fullRun?.numerical_applicable || 0} applicable).`}
              />
              <KpiCard
                label="Abstention F1 & Security"
                value={formatScore(focusCm.f1_score, 3)}
                badge={`Security ${formatPct(
                  activeSystem.security_pass_rate ??
                    fullRun?.security_pass_rate,
                )}${activeSystem.security_applicable === 0 ? " (full_sql_rag ref)" : ""}`}
                badgeVariant={
                  (activeSystem.security_pass_rate ??
                    fullRun?.security_pass_rate ??
                    1) === 1
                    ? "success"
                    : "destructive"
                }
                delta={`Clarification ${
                  focusCm.clarification_total > 0
                    ? `${focusCm.clarification_correct}/${focusCm.clarification_total}`
                    : "n/a"
                } · FP=${focusCm.fp ?? 0} FN=${focusCm.fn ?? 0}`}
                deltaTone={focusCm.fp === 0 ? "positive" : "neutral"}
                subtext="Infra timeouts excluded from abstentions; multi-turn clarification accuracy tracked separately."
              />
              <KpiCard
                label="Hybrid Retrieval nDCG@5 / MRR"
                value={formatScore(
                  activeSystem.retrieval_ndcg_at_5 ??
                    hybridRun?.retrieval_ndcg_at_5,
                  3,
                )}
                badge={
                  activeSystem.retrieval_applicable > 0
                    ? activeSystem.system_id
                    : "rag_hybrid"
                }
                badgeVariant="secondary"
                delta={`Hit@5 ${formatPct(
                  activeSystem.retrieval_hit_rate_at_5 ??
                    hybridRun?.retrieval_hit_rate_at_5,
                )} · MRR ${formatScore(
                  activeSystem.retrieval_mrr ?? hybridRun?.retrieval_mrr,
                  3,
                )}`}
                deltaTone="positive"
                subtext={`Citation Validity: ${formatPct(
                  activeSystem.citation_validity_rate ??
                    fullRun?.citation_validity_rate,
                )} · Unsupported Claims: ${formatPct(
                  activeSystem.unsupported_claim_rate ??
                    fullRun?.unsupported_claim_rate,
                )}`}
              />
            </div>
          ) : null}

          {/* 6-System Comparison Matrix */}
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>
                    6-Configuration System & Ablation Comparison Matrix
                  </CardTitle>
                  <CardDescription>
                    Click any system row to update the Confusion Matrix, Category Breakdown, and
                    Latency Histogram below. Non-applicable sub-metrics render cleanly as n/a.
                  </CardDescription>
                </div>
                {activeSystem ? (
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-[#475569]">Inspecting:</span>
                    <Select
                      value={activeSystem.system_id}
                      onValueChange={setSelectedSystemId}
                    >
                      <SelectTrigger
                        size="sm"
                        aria-label="Inspect system configuration"
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {runs.map((r) => (
                          <SelectItem key={r.system_id} value={r.system_id}>
                            {r.system_id}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ) : null}
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#E2E8F0] bg-slate-50/90 text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                      <th className="px-3 py-2.5">System Configuration</th>
                      <th className="px-2.5 py-2.5">Provider Mode</th>
                      <th className="px-2.5 py-2.5 text-right">n</th>
                      <th className="px-2.5 py-2.5 text-right">Overall</th>
                      <th className="px-2.5 py-2.5 text-right">Dev</th>
                      <th className="px-2.5 py-2.5 text-right">Held-Out</th>
                      <th className="px-2.5 py-2.5 text-right">Num Acc</th>
                      <th className="px-2.5 py-2.5 text-right">SQL Sem</th>
                      <th className="px-2.5 py-2.5 text-right">Ret MRR</th>
                      <th className="px-2.5 py-2.5 text-right">nDCG@5</th>
                      <th className="px-2.5 py-2.5 text-right">Cit Valid</th>
                      <th className="px-2.5 py-2.5 text-right">Security</th>
                      <th className="px-2.5 py-2.5 text-right">Abst F1</th>
                      <th className="px-3 py-2.5 text-right">Mean Lat</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((run) => {
                      const isSelected = run.system_id === activeSystem?.system_id;
                      const badge = providerKindBadge(run.provider_kind);
                      const cm = (run.confusion_matrix ??
                        {}) as unknown as EvaluationConfusionMatrix;
                      const meanLat = (run.latency_stats_ms ?? {}).mean_ms;
                      return (
                        <tr
                          key={run.system_id}
                          onClick={() => setSelectedSystemId(run.system_id)}
                          className={`cursor-pointer border-b border-[#E2E8F0] transition-colors ${
                            isSelected
                              ? "bg-blue-50/60"
                              : "bg-white hover:bg-slate-50"
                          }`}
                        >
                          <td className="px-3 py-2.5">
                            <div className="font-mono text-xs font-semibold text-[#0F172A]">
                              {run.system_id}
                            </div>
                            <div className="text-[11px] text-[#475569]">
                              {run.system_label}
                            </div>
                          </td>
                          <td className="px-2.5 py-2.5">
                            <Badge variant={badge.variant} className="text-[10px]">
                              {badge.label}
                            </Badge>
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {run.total_cases}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono font-semibold text-[#0F172A]">
                            {formatPct(run.overall_pass_rate)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono text-emerald-700">
                            {formatPct(run.dev_pass_rate)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono text-amber-700">
                            {formatPct(run.heldout_pass_rate)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatPct(run.numerical_correctness)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatPct(run.sql_semantic_correctness)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatScore(run.retrieval_mrr, 3)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatScore(run.retrieval_ndcg_at_5, 3)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatPct(run.citation_validity_rate)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatPct(run.security_pass_rate)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-mono">
                            {formatScore(cm.f1_score, 3)}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono text-[#475569]">
                            {formatMs(meanLat)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          {/* Deep Dive Tabs */}
          <Tabs value={activeTab} onValueChange={setActiveTab}>
            <TabsList>
              <TabsTrigger value="overview">
                <Activity className="size-3.5" />
                Overview & Diagnostics
              </TabsTrigger>
              <TabsTrigger value="cases">
                <Search className="size-3.5" />
                Benchmark Cases ({casesQuery.data?.total ?? 0})
              </TabsTrigger>
              <TabsTrigger value="failures">
                <AlertOctagon className="size-3.5" />
                Failure Cards ({failures.length}) & Judge ({judgeSample.length})
              </TabsTrigger>
            </TabsList>

            {/* Tab 1: Overview & Diagnostics */}
            <TabsContent value="overview" className="space-y-4">
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <PassRateAblationChart
                  runs={runs}
                  selectedSystemId={activeSystem?.system_id ?? "full_sql_rag"}
                  onSelectSystem={setSelectedSystemId}
                />
                <RetrievalComparisonChart runs={runs} />
              </div>

              {activeSystem ? (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                  <CategoryAccuracyChart run={activeSystem} />
                  <div className="space-y-4">
                    <ConfusionMatrixCard run={activeSystem} />
                    <LatencyHistogramChart run={activeSystem} />
                  </div>
                </div>
              ) : null}
            </TabsContent>

            {/* Tab 2: Filterable Benchmark Cases */}
            <TabsContent value="cases" className="space-y-3">
              <Card>
                <CardHeader>
                  <CardTitle>Golden Benchmark Case Explorer</CardTitle>
                  <CardDescription>
                    Filter evaluated prompt outcomes by system, split, question category, or
                    failure taxonomy. Click any row to open Ground Truth vs Actual output and
                    sub-check gates.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-6">
                    <Select
                      value={caseSystemFilter}
                      onValueChange={setCaseSystemFilter}
                    >
                      <SelectTrigger className="w-full" aria-label="Filter by system">
                        <SelectValue placeholder="All systems" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All systems</SelectItem>
                        {runs.map((r) => (
                          <SelectItem key={r.system_id} value={r.system_id}>
                            {r.system_id}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>

                    <Select
                      value={caseSplitFilter}
                      onValueChange={setCaseSplitFilter}
                    >
                      <SelectTrigger className="w-full" aria-label="Filter by split">
                        <SelectValue placeholder="All splits" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All splits</SelectItem>
                        <SelectItem value="dev">dev</SelectItem>
                        <SelectItem value="heldout">heldout</SelectItem>
                      </SelectContent>
                    </Select>

                    <Select
                      value={caseCategoryFilter}
                      onValueChange={setCaseCategoryFilter}
                    >
                      <SelectTrigger className="w-full" aria-label="Filter by category">
                        <SelectValue placeholder="All categories" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All categories</SelectItem>
                        {allCategories.map((cat) => (
                          <SelectItem key={cat} value={cat}>
                            {formatCategoryLabel(cat)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>

                    <Select
                      value={caseOutcomeFilter}
                      onValueChange={setCaseOutcomeFilter}
                    >
                      <SelectTrigger className="w-full" aria-label="Filter by pass status">
                        <SelectValue placeholder="All outcomes" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All outcomes</SelectItem>
                        <SelectItem value="passed">Passed only</SelectItem>
                        <SelectItem value="failed">Failed only</SelectItem>
                      </SelectContent>
                    </Select>

                    <Select
                      value={caseFailureFilter}
                      onValueChange={setCaseFailureFilter}
                    >
                      <SelectTrigger
                        className="w-full"
                        aria-label="Filter by failure category"
                      >
                        <SelectValue placeholder="All failures" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All failure types</SelectItem>
                        {allFailureCategories.map((fc) => (
                          <SelectItem key={fc} value={fc}>
                            {formatFailureLabel(fc)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>

                    <div className="relative">
                      <Search className="pointer-events-none absolute top-2.5 left-2.5 size-3.5 text-[#475569]" />
                      <Input
                        value={caseSearchText}
                        onChange={(e) => setCaseSearchText(e.target.value)}
                        placeholder="Search ID or prompt…"
                        aria-label="Search benchmark cases"
                        className="h-8 pl-8 text-xs"
                      />
                    </div>
                  </div>

                  {casesQuery.isPending ? (
                    <LoadingBlock title="Filtering benchmark cases…" rows={5} />
                  ) : (
                    <div data-testid="eval-cases-table-wrap">
                      <DataTable
                        data={caseRows}
                        columns={caseColumns}
                        pageSize={15}
                        emptyMessage="No evaluated benchmark cases match the active filters."
                        onRowClick={(row) => {
                          setInspectedOutcome(row);
                          setDrawerOpen(true);
                        }}
                      />
                    </div>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            {/* Tab 3: Failure Analysis & Supplementary Judge */}
            <TabsContent value="failures" className="space-y-4">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>
                        Structured Failure Taxonomy & Root-Cause Analysis
                      </CardTitle>
                      <CardDescription>
                        Every recorded failure across baselines and full systems — no errors are
                        hidden and held-out failures are preserved without post-hoc overfitting.
                      </CardDescription>
                    </div>
                    <div className="flex items-center gap-2 text-xs">
                      <span className="text-[#475569]">Filter system:</span>
                      <Button
                        size="sm"
                        variant={
                          caseSystemFilter === "full_sql_rag"
                            ? "default"
                            : "outline"
                        }
                        onClick={() =>
                          setCaseSystemFilter(
                            caseSystemFilter === "full_sql_rag"
                              ? "all"
                              : "full_sql_rag",
                          )
                        }
                      >
                        full_sql_rag only (
                        {failures.filter((f) => f.system_id === "full_sql_rag").length}
                        )
                      </Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  {(() => {
                    const filteredFailures = failures.filter(
                      (f) =>
                        caseSystemFilter === "all" ||
                        f.system_id === caseSystemFilter,
                    );
                    const visibleFailures = showAllFailures
                      ? filteredFailures
                      : filteredFailures.slice(0, 24);
                    return (
                      <>
                        {filteredFailures.length > 24 ? (
                          <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-xs text-[#475569]">
                            <span>
                              Showing {visibleFailures.length} of{" "}
                              {filteredFailures.length} recorded failures
                            </span>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => setShowAllFailures((v) => !v)}
                            >
                              {showAllFailures
                                ? "Show first 24"
                                : `Show all ${filteredFailures.length} failure cards`}
                            </Button>
                          </div>
                        ) : null}
                        {visibleFailures.map((f) => (
                          <div
                            key={`${f.system_id}-${f.benchmark_id}`}
                            className="rounded-md border border-[#E2E8F0] bg-slate-50/50 p-3 text-xs space-y-2"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-mono font-semibold text-[#0F172A]">
                                  {f.benchmark_id}
                                </span>
                                <Badge variant="secondary" className="font-mono text-[10px]">
                                  {f.system_id}
                                </Badge>
                                <Badge
                                  variant={f.split === "heldout" ? "warning" : "primary"}
                                  className="text-[10px]"
                                >
                                  {f.split}
                                </Badge>
                                <Badge variant="destructive" className="text-[10px]">
                                  {formatFailureLabel(f.failure_category)}
                                </Badge>
                                <Badge variant="outline" className="text-[10px]">
                                  {formatCategoryLabel(f.category)}
                                </Badge>
                              </div>
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() =>
                                  openCaseByKey(f.system_id, f.benchmark_id)
                                }
                              >
                                Inspect Case
                              </Button>
                            </div>

                            <p className="font-medium text-[#0F172A]">{f.question}</p>

                            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                              <div className="rounded border border-[#E2E8F0] bg-white p-2">
                                <span className="font-semibold text-[#475569]">
                                  Expected:{" "}
                                </span>
                                <span className="text-[#334155]">
                                  {f.expected_behaviour}
                                </span>
                              </div>
                              <div className="rounded border border-[#E2E8F0] bg-white p-2">
                                <span className="font-semibold text-[#475569]">
                                  Root Cause:{" "}
                                </span>
                                <span className="text-[#334155]">
                                  {f.probable_root_cause}
                                </span>
                              </div>
                            </div>

                            <div className="rounded border border-blue-100 bg-blue-50/40 px-2.5 py-1.5 text-[11px] text-[#1E3A8A]">
                              <span className="font-semibold">Proposed Improvement & Regression Gate: </span>
                              {f.proposed_improvement} · {f.regression_recommendation}
                            </div>
                          </div>
                        ))}
                      </>
                    );
                  })()}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>
                        Supplementary LLM-as-a-Judge Audit Sample
                      </CardTitle>
                      <CardDescription>
                        Rubric-guided 1–5 scoring on factual consistency, citation faithfulness,
                        scope awareness, and answer completeness. Strictly supplementary — never
                        overrides deterministic verification results.
                      </CardDescription>
                    </div>
                    <Badge variant="warning" className="text-[10px]">
                      <ShieldAlert className="size-3" />
                      Human Audit Reconciliation Supported
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#E2E8F0] bg-slate-50 text-[10px] font-semibold text-[#475569] uppercase">
                          <th className="px-3 py-2">Case</th>
                          <th className="px-2.5 py-2">Judge Provider</th>
                          <th className="px-2 py-2 text-center">Fact</th>
                          <th className="px-2 py-2 text-center">Cite</th>
                          <th className="px-2 py-2 text-center">Scope</th>
                          <th className="px-2 py-2 text-center">Comp</th>
                          <th className="px-2.5 py-2">Judge Verdict</th>
                          <th className="px-2.5 py-2">Deterministic</th>
                          <th className="px-3 py-2">Rationale</th>
                        </tr>
                      </thead>
                      <tbody>
                        {judgeSample.map((j) => {
                          const badge = providerKindBadge(j.provider_kind);
                          return (
                            <tr
                              key={`${j.system_id}-${j.benchmark_id}`}
                              className="border-b border-[#E2E8F0] bg-white"
                            >
                              <td className="px-3 py-2 font-mono font-semibold text-[#0F172A]">
                                {j.benchmark_id}
                              </td>
                              <td className="px-2.5 py-2">
                                <Badge variant={badge.variant} className="text-[10px]">
                                  {badge.label}
                                </Badge>
                              </td>
                              <td className="px-2 py-2 text-center font-mono">
                                {j.factual_consistency}/5
                              </td>
                              <td className="px-2 py-2 text-center font-mono">
                                {j.citation_faithfulness}/5
                              </td>
                              <td className="px-2 py-2 text-center font-mono">
                                {j.scope_awareness}/5
                              </td>
                              <td className="px-2 py-2 text-center font-mono">
                                {j.answer_completeness}/5
                              </td>
                              <td className="px-2.5 py-2">
                                <Badge
                                  variant={
                                    j.overall_verdict === "pass"
                                      ? "success"
                                      : j.overall_verdict === "partial"
                                        ? "warning"
                                        : "destructive"
                                  }
                                  className="text-[10px]"
                                >
                                  {j.overall_verdict}
                                </Badge>
                              </td>
                              <td className="px-2.5 py-2">
                                {j.deterministic_passed ? (
                                  <span className="inline-flex items-center gap-1 text-emerald-700">
                                    <CheckCircle2 className="size-3.5" />
                                    Pass
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1 text-rose-700">
                                    <ShieldCheck className="size-3.5" />
                                    Fail
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-2 text-[#334155]">
                                {j.rationale}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>

          {/* Environment & Experimental Notes Footer */}
          {(latest.environment_notes ?? []).length > 0 ? (
            <Card>
              <CardHeader>
                <CardTitle>Experimental Methodology & Environment Notes</CardTitle>
              </CardHeader>
              <CardContent className="space-y-1 text-xs text-[#475569]">
                {(latest.environment_notes ?? []).map((note, idx) => (
                  <p key={idx}>• {note}</p>
                ))}
              </CardContent>
            </Card>
          ) : null}

          <CaseInspectorDrawer
            outcome={inspectedOutcome}
            failure={
              inspectedOutcome
                ? failureMap.get(
                    `${inspectedOutcome.system_id}::${inspectedOutcome.benchmark_id}`,
                  ) ?? null
                : null
            }
            judgeRecord={
              inspectedOutcome
                ? judgeMap.get(
                    `${inspectedOutcome.system_id}::${inspectedOutcome.benchmark_id}`,
                  ) ?? null
                : null
            }
            open={drawerOpen}
            onOpenChange={setDrawerOpen}
          />
        </>
      )}
    </div>
  );
}
