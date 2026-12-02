"use client";

import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Code2, Copy, Database, Wrench } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AnalystToolTraceModel } from "@/lib/api/types";
import { getScopeGroupShortLabel } from "@/lib/constants";

export interface AnalystAuditPanelProps {
  toolInvocation: AnalystToolTraceModel;
  executedSql?: string | null;
  methodology: string;
  formula?: string | null;
  units: string[];
  reportingPeriods: string[];
  reportingScopes: string[];
  scopeGroups: string[];
}

export function AnalystAuditPanel({
  toolInvocation,
  executedSql,
  methodology,
  formula,
  units,
  reportingPeriods,
  reportingScopes,
  scopeGroups,
}: AnalystAuditPanelProps) {
  const [expanded, setExpanded] = useState(Boolean(executedSql));
  const [copiedSql, setCopiedSql] = useState(false);

  const handleCopySql = async () => {
    if (!executedSql) return;
    try {
      await navigator.clipboard.writeText(executedSql);
      setCopiedSql(true);
      setTimeout(() => setCopiedSql(false), 1800);
    } catch {
      // Clipboard unavailable in headless environments
    }
  };

  return (
    <div className="rounded-md border border-[#E2E8F0] bg-[#F8FAFC]">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between px-3.5 py-2 text-left text-xs font-medium text-[#334155] hover:bg-[#F1F5F9]"
        aria-expanded={expanded}
      >
        <span className="flex items-center gap-2">
          {expanded ? (
            <ChevronDown className="size-3.5 text-[#64748B]" />
          ) : (
            <ChevronRight className="size-3.5 text-[#64748B]" />
          )}
          <Code2 className="size-3.5 text-[#1D4ED8]" />
          <span>Analytical Audit Trail</span>
          <Badge variant="outline" className="font-mono text-[10px]">
            {toolInvocation.execution_path === "constrained_sql"
              ? "Constrained SQL (AST Validated)"
              : toolInvocation.execution_path === "hybrid_sql_rag"
                ? `Hybrid SQL + RAG (${toolInvocation.tool_name ?? "phase3+rag"})`
                : toolInvocation.execution_path === "rag_retrieval"
                  ? "Hybrid Document RAG (BM25 + FAISS)"
                  : toolInvocation.execution_path === "analytical_tool"
                    ? `Tool: ${toolInvocation.tool_name ?? "phase3"}`
                    : "Guardrail"}
          </Badge>
        </span>
        <span className="text-[11px] text-[#64748B]">
          {scopeGroups.map((s) => getScopeGroupShortLabel(s)).join(" · ") || "Read-only DuckDB"}
        </span>
      </button>

      {expanded ? (
        <div className="space-y-3 border-t border-[#E2E8F0] bg-white p-3.5 text-xs">
          {methodology ? (
            <div>
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Methodology
              </div>
              <p className="leading-relaxed text-[#0F172A]">{methodology}</p>
            </div>
          ) : null}

          {formula ? (
            <div>
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                Authoritative Formula
              </div>
              <pre className="overflow-x-auto rounded border border-[#E2E8F0] bg-[#F6F8FA] px-2.5 py-2 font-mono text-[11px] text-[#0F172A]">
                {formula}
              </pre>
            </div>
          ) : null}

          {executedSql ? (
            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  <Database className="size-3 text-[#0F766E]" />
                  <span>Executed Read-Only DuckDB SQL</span>
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-[11px]"
                  onClick={handleCopySql}
                >
                  {copiedSql ? (
                    <>
                      <Check className="mr-1 size-3 text-emerald-600" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="mr-1 size-3" />
                      Copy SQL
                    </>
                  )}
                </Button>
              </div>
              <pre className="overflow-x-auto rounded border border-[#E2E8F0] bg-[#0F172A] px-3 py-2.5 font-mono text-[11px] leading-relaxed text-[#E2E8F0]">
                {executedSql}
              </pre>
            </div>
          ) : null}

          {toolInvocation.tool_name ? (
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="rounded border border-[#E2E8F0] bg-[#F8FAFC] p-2.5">
                <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  <Wrench className="size-3 text-[#1D4ED8]" />
                  <span>Selected Tool & Wrapped Modules</span>
                </div>
                <div className="font-mono text-[11px] text-[#0F172A]">
                  {toolInvocation.tool_name}
                </div>
                {(toolInvocation.wrapped_functions ?? []).length > 0 ? (
                  <div className="mt-1 space-y-0.5 font-mono text-[10px] text-[#64748B]">
                    {(toolInvocation.wrapped_functions ?? []).map((fn) => (
                      <div key={fn}>{fn}</div>
                    ))}
                  </div>
                ) : null}
              </div>

              <div className="rounded border border-[#E2E8F0] bg-[#F8FAFC] p-2.5">
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Scope, Units & Period Metadata
                </div>
                <div className="space-y-1 text-[11px] text-[#334155]">
                  <div>
                    <span className="text-[#64748B]">Scope Groups:</span>{" "}
                    <span className="font-mono">
                      {scopeGroups.length > 0 ? scopeGroups.join(", ") : "—"}
                    </span>
                  </div>
                  <div>
                    <span className="text-[#64748B]">Scopes:</span>{" "}
                    <span className="font-mono">
                      {reportingScopes.length > 0 ? reportingScopes.join(", ") : "—"}
                    </span>
                  </div>
                  <div>
                    <span className="text-[#64748B]">Units / Periods:</span>{" "}
                    <span className="font-mono">
                      {[...units, ...reportingPeriods].join(" · ") || "—"}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
