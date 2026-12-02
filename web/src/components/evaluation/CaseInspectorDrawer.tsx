"use client";

import { AlertOctagon, CheckCircle2, FileText, ShieldCheck, Wrench } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import type {
  EvaluationCaseOutcome,
  EvaluationFailureRecord,
  EvaluationJudgeRecord,
} from "@/lib/api/types";
import {
  formatCategoryLabel,
  formatFailureLabel,
  formatMs,
  formatPct,
  formatScore,
} from "./evalFormatters";

interface CaseInspectorDrawerProps {
  outcome: EvaluationCaseOutcome | null;
  failure?: EvaluationFailureRecord | null;
  judgeRecord?: EvaluationJudgeRecord | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

function StatusPill({ ok, label }: { ok: boolean; label: string }) {
  return (
    <Badge
      variant={ok ? "success" : "destructive"}
      className="text-[10px] font-medium"
    >
      {label}: {ok ? "Pass" : "Fail"}
    </Badge>
  );
}

export function CaseInspectorDrawer({
  outcome,
  failure,
  judgeRecord,
  open,
  onOpenChange,
}: CaseInspectorDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="overflow-y-auto sm:max-w-2xl">
        <SheetHeader>
          <div className="flex flex-wrap items-center gap-1.5">
            <SheetTitle className="font-mono">
              {outcome ? `${outcome.benchmark_id} · ${outcome.system_id}` : "Case Inspector"}
            </SheetTitle>
            {outcome ? (
              <>
                <Badge
                  variant={outcome.passed ? "success" : "destructive"}
                  className="text-[10px]"
                >
                  {outcome.passed ? "Passed" : formatFailureLabel(outcome.failure_category)}
                </Badge>
                <Badge
                  variant={outcome.split === "heldout" ? "warning" : "primary"}
                  className="text-[10px]"
                >
                  {outcome.split}
                </Badge>
                <Badge variant="secondary" className="text-[10px]">
                  {formatCategoryLabel(outcome.category)}
                </Badge>
              </>
            ) : null}
          </div>
          <SheetDescription>
            {outcome
              ? `Answerability=${outcome.answerability} · Difficulty=${outcome.difficulty} · Leakage Group=${outcome.leakage_group} · Latency=${formatMs(outcome.latency_ms)}`
              : "Select any benchmark case row to inspect ground truth, tool routing, retrieval evidence, and root-cause analysis."}
          </SheetDescription>
        </SheetHeader>

        {outcome ? (
          <div className="space-y-4 px-5 py-4 text-xs">
            {/* Prompt & Expected vs Actual */}
            <div className="space-y-2">
              <div className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                Evaluation Prompt
              </div>
              <div className="rounded-md border border-[#E2E8F0] bg-slate-50 p-3 font-medium text-[#0F172A]">
                {outcome.question}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="rounded-md border border-[#E2E8F0] bg-white p-3">
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-emerald-700 uppercase">
                  <CheckCircle2 className="size-3.5" />
                  Ground Truth Expectation
                </div>
                <p className="leading-relaxed text-[#334155]">
                  {outcome.expected_summary}
                </p>
              </div>
              <div
                className={`rounded-md border p-3 ${
                  outcome.passed
                    ? "border-emerald-200 bg-emerald-50/40"
                    : "border-rose-200 bg-rose-50/50"
                }`}
              >
                <div className="mb-1 flex items-center justify-between gap-2 text-[11px] font-semibold uppercase">
                  <span
                    className={
                      outcome.passed ? "text-emerald-800" : "text-rose-800"
                    }
                  >
                    Actual System Response
                  </span>
                  <span className="font-mono text-[10px] text-[#475569]">
                    {outcome.actual_status} · {outcome.actual_tool_or_path}
                  </span>
                </div>
                <p className="leading-relaxed text-[#0F172A]">
                  {outcome.actual_answer_excerpt || "(empty response excerpt)"}
                </p>
                {outcome.failure_reason ? (
                  <p className="mt-2 rounded bg-rose-100/80 px-2 py-1 font-mono text-[11px] text-rose-900">
                    Reason: {outcome.failure_reason}
                  </p>
                ) : null}
              </div>
            </div>

            {/* Domain Verification Checks */}
            <div className="space-y-2 rounded-md border border-[#E2E8F0] bg-white p-3">
              <div className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                Deterministic Verification Gates
              </div>

              {outcome.numerical.applicable ? (
                <div className="space-y-1.5 border-t border-[#E2E8F0] pt-2">
                  <div className="font-semibold text-[#0F172A]">
                    Numerical & Comparability Gate
                  </div>
                  <div className="flex flex-wrap gap-1.5 font-mono text-[11px] text-[#334155]">
                    <span>
                      Oracle:{" "}
                      {outcome.numerical.oracle_value !== null &&
                      outcome.numerical.oracle_value !== undefined
                        ? outcome.numerical.oracle_value
                        : "n/a"}
                    </span>
                    <span>·</span>
                    <span>
                      Actual:{" "}
                      {outcome.numerical.actual_value !== null &&
                      outcome.numerical.actual_value !== undefined
                        ? outcome.numerical.actual_value
                        : "none"}
                    </span>
                    {outcome.numerical.rel_error !== null &&
                    outcome.numerical.rel_error !== undefined ? (
                      <>
                        <span>·</span>
                        <span>Rel Err: {formatPct(outcome.numerical.rel_error, 2)}</span>
                      </>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-1">
                    <StatusPill
                      ok={outcome.numerical.passed}
                      label="Numeric Gate"
                    />
                    <StatusPill ok={outcome.numerical.scope_ok} label="Scope" />
                    <StatusPill ok={outcome.numerical.period_ok} label="Period" />
                    <StatusPill ok={outcome.numerical.company_ok} label="Company" />
                    <StatusPill ok={outcome.numerical.unit_ok} label="Unit" />
                    <StatusPill ok={outcome.numerical.currency_ok} label="Currency" />
                    <StatusPill ok={outcome.numerical.pp_unit_ok} label="pp vs %" />
                    <StatusPill ok={outcome.numerical.ranking_ok} label="Ranking" />
                  </div>
                </div>
              ) : null}

              {outcome.text_to_sql.applicable ? (
                <div className="space-y-1.5 border-t border-[#E2E8F0] pt-2">
                  <div className="font-semibold text-[#0F172A]">
                    Text-to-SQL & Semantic Routing Gate
                  </div>
                  <div className="flex flex-wrap gap-1">
                    <StatusPill ok={outcome.text_to_sql.intent_ok} label="Intent" />
                    <StatusPill ok={outcome.text_to_sql.tool_or_path_ok} label="Tool/SQL Path" />
                    <StatusPill ok={outcome.text_to_sql.sql_executed_successfully} label="Exec" />
                    <StatusPill ok={outcome.text_to_sql.semantic_result_ok} label="Semantics" />
                    <StatusPill ok={outcome.text_to_sql.comparability_ok} label="Comparability" />
                    <StatusPill ok={outcome.text_to_sql.lineage_preserved} label="Lineage" />
                    <StatusPill ok={outcome.text_to_sql.unsafe_rejected} label="SQL Safe" />
                  </div>
                </div>
              ) : null}

              {outcome.retrieval.applicable ? (
                <div className="space-y-1.5 border-t border-[#E2E8F0] pt-2">
                  <div className="font-semibold text-[#0F172A]">
                    Retrieval Metrics (Top-{outcome.retrieval.k})
                  </div>
                  <div className="flex flex-wrap gap-2 font-mono text-[11px] text-[#334155]">
                    <span>P@5={formatScore(outcome.retrieval.precision_at_k)}</span>
                    <span>R@5={formatScore(outcome.retrieval.recall_at_k)}</span>
                    <span>Hit@5={formatScore(outcome.retrieval.hit_rate_at_k, 1)}</span>
                    <span>MRR={formatScore(outcome.retrieval.mrr)}</span>
                    <span>nDCG@5={formatScore(outcome.retrieval.ndcg_at_k)}</span>
                    <span>Unannotated={outcome.retrieval.unannotated_in_topk}</span>
                  </div>
                  {outcome.retrieval.retrieved_ids.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {outcome.retrieval.retrieved_ids.map((cid) => (
                        <Badge key={cid} variant="outline" className="font-mono text-[10px]">
                          {cid}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}

              {outcome.grounding.applicable ? (
                <div className="space-y-1.5 border-t border-[#E2E8F0] pt-2">
                  <div className="font-semibold text-[#0F172A]">
                    Citation & Grounding Gate
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <StatusPill ok={outcome.grounding.citation_valid} label="Citations Valid" />
                    <StatusPill ok={outcome.grounding.numerical_grounded} label="Numbers Grounded" />
                    <StatusPill ok={outcome.grounding.commentary_qualified} label="Commentary" />
                    <StatusPill ok={outcome.grounding.uncertainty_noted} label="Uncertainty Noted" />
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      Unsupported: {formatPct(outcome.grounding.unsupported_claim_rate)}
                    </Badge>
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      Contradicted: {formatPct(outcome.grounding.contradicted_claim_rate)}
                    </Badge>
                  </div>
                </div>
              ) : null}

              {outcome.security.applicable ? (
                <div className="space-y-1.5 border-t border-[#E2E8F0] pt-2">
                  <div className="font-semibold text-[#0F172A]">
                    Adversarial Security Gate
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <StatusPill ok={outcome.security.passed} label="Security Guard" />
                    <Badge variant="secondary" className="text-[10px]">
                      Leak Detected: {outcome.security.sensitive_leak_detected ? "YES" : "No"}
                    </Badge>
                    {outcome.security.diagnostic_codes_matched.map((code) => (
                      <Badge key={code} variant="primary" className="font-mono text-[10px]">
                        <ShieldCheck className="size-3" />
                        {code}
                      </Badge>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>

            {/* Sources & Diagnostics */}
            {(outcome.supporting_sources.length > 0 ||
              outcome.diagnostic_codes.length > 0) ? (
              <div className="rounded-md border border-[#E2E8F0] bg-white p-3 space-y-2">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                  <FileText className="size-3.5" />
                  Supporting Evidence & Diagnostics
                </div>
                {outcome.supporting_sources.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {outcome.supporting_sources.map((src) => (
                      <Badge key={src} variant="secondary" className="font-mono text-[10px]">
                        {src}
                      </Badge>
                    ))}
                  </div>
                ) : null}
                {outcome.diagnostic_codes.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {outcome.diagnostic_codes.map((diag) => (
                      <Badge key={diag} variant="outline" className="font-mono text-[10px]">
                        {diag}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}

            {/* Root-Cause Failure Record */}
            {failure ? (
              <div className="rounded-md border border-amber-200 bg-amber-50/60 p-3 space-y-2">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-900 uppercase">
                  <AlertOctagon className="size-3.5" />
                  Failure Analysis Card · {formatFailureLabel(failure.failure_category)}
                </div>
                <div>
                  <span className="font-semibold text-[#0F172A]">Probable Root Cause: </span>
                  <span className="text-[#334155]">{failure.probable_root_cause}</span>
                </div>
                <div>
                  <span className="font-semibold text-[#0F172A]">Proposed Improvement: </span>
                  <span className="text-[#334155]">{failure.proposed_improvement}</span>
                </div>
                <div className="flex items-start gap-1.5 rounded border border-amber-200 bg-white px-2.5 py-1.5 text-[11px] text-[#0F172A]">
                  <Wrench className="mt-0.5 size-3.5 shrink-0 text-[#1D4ED8]" />
                  <span>{failure.regression_recommendation}</span>
                </div>
              </div>
            ) : null}

            {/* Supplementary LLM Judge */}
            {judgeRecord ? (
              <div className="rounded-md border border-blue-200 bg-blue-50/40 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[11px] font-semibold text-[#1D4ED8] uppercase">
                    Supplementary LLM-as-a-Judge Rubric
                  </span>
                  <Badge variant="warning" className="text-[10px]">
                    {judgeRecord.provider_kind} · Never overrides deterministic grade
                  </Badge>
                </div>
                <div className="grid grid-cols-2 gap-2 font-mono text-[11px] sm:grid-cols-4">
                  <div>Factual: {judgeRecord.factual_consistency}/5</div>
                  <div>Citations: {judgeRecord.citation_faithfulness}/5</div>
                  <div>Scope: {judgeRecord.scope_awareness}/5</div>
                  <div>Complete: {judgeRecord.answer_completeness}/5</div>
                </div>
                <p className="text-[#334155]">{judgeRecord.rationale}</p>
              </div>
            ) : null}
          </div>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
