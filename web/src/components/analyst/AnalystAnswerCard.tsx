"use client";

import { useMemo } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileSearch,
  HelpCircle,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import type {
  AnalystAskResponse,
  DiagnosticMessageModel,
  SourceReferenceModel,
} from "@/lib/api/types";
import { formatMetricValue, formatNumber, formatPeriodShort } from "@/lib/format";
import { AnalystAuditPanel } from "./AnalystAuditPanel";
import { AnalystChartCard } from "./AnalystChartCard";
import { RagEvidencePanel } from "./RagEvidencePanel";

export interface AnalystAnswerCardProps {
  response: AnalystAskResponse;
  onSelectClarification: (refinedQuestion: string) => void;
}

const STATUS_BADGE_MAP: Record<
  AnalystAskResponse["status"],
  {
    label: string;
    variant: "success" | "warning" | "primary" | "destructive" | "outline";
    icon: typeof CheckCircle2;
  }
> = {
  answered: {
    label: "Verified Answer",
    variant: "success",
    icon: CheckCircle2,
  },
  partial: {
    label: "Partial Coverage",
    variant: "warning",
    icon: AlertTriangle,
  },
  needs_clarification: {
    label: "Clarification Required",
    variant: "primary",
    icon: HelpCircle,
  },
  abstained: {
    label: "Abstained (Guardrail)",
    variant: "destructive",
    icon: ShieldAlert,
  },
  error: {
    label: "Execution Error",
    variant: "destructive",
    icon: ShieldAlert,
  },
};

function formatColumnHeader(colKey: string): string {
  const known: Record<string, string> = {
    rank: "Rank",
    company_id: "ID",
    company_name: "Company",
    period_id: "Period",
    fiscal_period_code: "Fiscal",
    reporting_scope: "Reporting Scope",
    scope_group: "Scope Group",
    metric_id: "Metric",
    canonical_value: "Value",
    unit: "Unit",
    canonical_unit: "Unit",
    qoq_change: "QoQ",
    qoq_pct: "QoQ %",
    qoq_diff: "QoQ Diff",
    yoy_change: "YoY",
    yoy_pct: "YoY %",
    yoy_diff: "YoY Diff",
    delta_vs_peer_mean: "vs Peer Mean",
    pct_vs_peer_mean: "vs Mean %",
    market_share_pct: "Market Share %",
    capex_intensity_pct: "CAPEX Intensity %",
    post_indas116_margin_pct: "Reported Margin %",
    pre_indas116_cash_margin_pct: "Cash Margin %",
    accounting_margin_wedge_pp: "Wedge (pp)",
    validation_status: "Status",
    review_reason: "Review Reason",
    source_id: "Source",
  };
  return known[colKey] ?? colKey.replaceAll("_", " ");
}

function formatTableCell(
  colKey: string,
  val: unknown,
  row: Record<string, unknown>,
  defaultUnit: string,
): string {
  if (val === null || val === undefined || val === "") return "—";
  if (typeof val === "number") {
    if (!Number.isFinite(val)) return "—";
    if (colKey === "rank" || colKey === "source_page_number" || colKey === "quarters_observed") {
      return String(Math.round(val));
    }
    if (colKey.endsWith("_pct") || colKey.endsWith("_share_pct") || colKey === "pct_vs_peer_mean") {
      return `${formatNumber(val, 2)}%`;
    }
    if (colKey.endsWith("_pp")) {
      return `${val >= 0 ? "+" : ""}${formatNumber(val, 2)} pp`;
    }
    if (colKey.endsWith("_cr") || colKey === "canonical_value" || colKey === "avg_value" || colKey === "min_value" || colKey === "max_value" || colKey === "cumulative_value") {
      const rowUnit =
        typeof row.unit === "string"
          ? row.unit
          : typeof row.canonical_unit === "string"
            ? row.canonical_unit
            : defaultUnit;
      return formatMetricValue(val, rowUnit || (colKey.endsWith("_cr") ? "INR_CRORE" : ""));
    }
    if (colKey === "qoq_change" || colKey === "yoy_change") {
      const unitCol = colKey.startsWith("qoq") ? row.qoq_unit : row.yoy_unit;
      const suffix = typeof unitCol === "string" ? unitCol : "%";
      return `${val >= 0 ? "+" : ""}${formatNumber(val, 2)} ${suffix}`;
    }
    return formatNumber(val, 2);
  }
  const s = String(val);
  if (colKey === "period_id" && /^\d{4}-Q[1-4]$/.test(s)) {
    return `${formatPeriodShort(s)} (${s})`;
  }
  return s;
}

export function AnalystAnswerCard({
  response,
  onSelectClarification,
}: AnalystAnswerCardProps) {
  const { openEvidence } = useEvidenceDrawer();
  const statusMeta = STATUS_BADGE_MAP[response.status];
  const StatusIcon = statusMeta.icon;
  const units = useMemo(() => response.units ?? [], [response.units]);
  const reportingPeriods = useMemo(
    () => response.reporting_periods ?? [],
    [response.reporting_periods],
  );
  const reportingScopes = useMemo(
    () => response.reporting_scopes ?? [],
    [response.reporting_scopes],
  );
  const scopeGroups = useMemo(
    () => response.scope_groups ?? [],
    [response.scope_groups],
  );
  const results = useMemo(() => response.results ?? [], [response.results]);
  const clarificationOptions = useMemo(
    () => response.clarification_options ?? [],
    [response.clarification_options],
  );
  const limitations = useMemo(
    () => response.limitations ?? [],
    [response.limitations],
  );
  const primaryUnit = units[0] ?? "";

  // Hide verbose raw URL columns inside compact data table when source evidence drawer handles full provenance
  const visibleColumns = useMemo(() => {
    const respCols = response.columns ?? [];
    const rawCols =
      respCols.length > 0
        ? respCols
        : results[0]
          ? Object.keys(results[0])
          : [];
    return rawCols.filter(
      (c) => c !== "document_url" && c !== "sha256_checksum" && c !== "qoq_unit" && c !== "yoy_unit",
    );
  }, [response.columns, results]);

  const tableColumns = useMemo<ColumnDef<Record<string, unknown>>[]>(() => {
    return visibleColumns.map((colKey) => ({
      accessorKey: colKey,
      header: formatColumnHeader(colKey),
      cell: ({ row }) => {
        const raw = row.original[colKey];
        const formatted = formatTableCell(colKey, raw, row.original, primaryUnit);
        const isNumeric = typeof raw === "number";
        return (
          <span
            className={
              isNumeric || colKey === "period_id" || colKey === "source_id"
                ? "font-mono text-xs tabular-nums"
                : "text-xs"
            }
          >
            {formatted}
          </span>
        );
      },
    }));
  }, [visibleColumns, primaryUnit]);

  const sourcesList = (response.sources ?? []) as SourceReferenceModel[];
  const diagnosticsList = (response.diagnostics ?? []) as DiagnosticMessageModel[];

  const handleOpenEvidence = () => {
    openEvidence({
      kind: "sources",
      title: "AI Analyst Evidence Citations",
      subtitle: `${sourcesList.length} verified primary source reference(s) backing this answer.`,
      formula: response.formula ?? undefined,
      methodology: response.methodology || undefined,
      sources: sourcesList,
      diagnostics: diagnosticsList,
      limitations,
    });
  };

  return (
    <Card className="border-[#E2E8F0] bg-white shadow-none" data-testid="analyst-answer-card">
      <CardHeader className="border-b border-[#E2E8F0] bg-[#F8FAFC]/80 px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={statusMeta.variant} className="gap-1 text-[11px]">
                <StatusIcon className="size-3" />
                <span>{statusMeta.label}</span>
              </Badge>
              <Badge variant="outline" className="font-mono text-[10px]">
                {response.resolved_intent}
              </Badge>
              <Badge variant="outline" className="font-mono text-[10px]">
                {response.llm_telemetry.mode === "deterministic_fallback"
                  ? "Deterministic Verified Engine"
                  : `${response.llm_telemetry.provider} · ${response.llm_telemetry.model}`}
              </Badge>
              {response.llm_telemetry.verification_passed ? (
                <Badge variant="success" className="gap-1 text-[10px]">
                  <ShieldCheck className="size-3" />
                  Numeric Guard Verified
                </Badge>
              ) : null}
            </div>
            <p className="text-sm font-semibold text-[#0F172A]">{response.question}</p>
          </div>

          <div className="flex items-center gap-2 font-mono text-[11px] text-[#64748B]">
            <span className="inline-flex items-center gap-1">
              <Clock className="size-3" />
              {response.execution_ms.toFixed(0)} ms
            </span>
            <span>·</span>
            <span>v:{response.dataset_version}</span>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 px-4 py-4">
        {/* Interpretation */}
        {response.status === "abstained" ? (
          <StateBanner
            variant="warning"
            title="Structured Guardrail / Abstention"
            message={response.interpretation}
          />
        ) : response.status === "needs_clarification" ? (
          <StateBanner
            variant="empty"
            title="Disambiguation Needed"
            message={response.interpretation}
          />
        ) : (
          <p className="whitespace-pre-line text-sm leading-relaxed text-[#0F172A]">
            {response.interpretation}
          </p>
        )}

        {/* Clickable Clarification Options */}
        {clarificationOptions.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {clarificationOptions.map((opt) => (
              <Button
                key={opt.refined_question}
                type="button"
                variant="outline"
                size="sm"
                className="h-auto border-[#CBD5E1] bg-[#F8FAFC] px-3 py-1.5 text-left text-xs font-medium text-[#0F172A] hover:border-[#1D4ED8] hover:bg-blue-50/50"
                onClick={() => onSelectClarification(opt.refined_question)}
              >
                {opt.label}
              </Button>
            ))}
          </div>
        ) : null}

        {/* ECharts Visualization */}
        {response.chart ? <AnalystChartCard chart={response.chart} /> : null}

        {/* Verified Tabular Output */}
        {results.length > 0 && tableColumns.length > 0 ? (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                Supporting Execution Results ({response.row_count} row{response.row_count === 1 ? "" : "s"})
              </h4>
              {units.length > 0 ? (
                <span className="font-mono text-[11px] text-[#64748B]">
                  Units: {units.join(", ")}
                </span>
              ) : null}
            </div>
            <DataTable
              data={results}
              columns={tableColumns}
              compact
              maxHeightClassName="max-h-72"
            />
          </div>
        ) : null}

        {/* Retrieved Document Excerpts, RRF Score Trace & Claim Attribution */}
        <RagEvidencePanel
          evidence={response.retrieved_evidence ?? []}
          metadata={response.retrieval_metadata}
          answerSections={response.answer_sections}
        />

        {/* Expandable Audit Trail (SQL / Tool / Formula / Methodology) */}
        <AnalystAuditPanel
          toolInvocation={response.tool_invocation}
          executedSql={response.executed_sql}
          methodology={response.methodology ?? ""}
          formula={response.formula}
          units={units}
          reportingPeriods={reportingPeriods}
          reportingScopes={reportingScopes}
          scopeGroups={scopeGroups}
        />

        {/* Diagnostics & Limitations */}
        {diagnosticsList.length > 0 || limitations.length > 0 ? (
          <DiagnosticsPanel
            title="Comparability, Coverage & Non-Causal Notes"
            diagnostics={diagnosticsList}
            limitations={limitations}
          />
        ) : null}
      </CardContent>

      <CardFooter className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] bg-[#F8FAFC] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-[#475569]">
          <FileSearch className="size-3.5 text-[#1D4ED8]" />
          <span>
            {sourcesList.length > 0
              ? `${sourcesList.length} primary PDF source citation(s) verified`
              : "No document citations attached for guardrail response"}
          </span>
          {sourcesList.slice(0, 3).map((s, idx) => (
            <Badge
              key={`${s.source_id}-${s.page_number ?? idx}`}
              variant="outline"
              className="bg-white font-mono text-[10px]"
            >
              {s.source_id}
              {s.page_number ? ` p.${s.page_number}` : ""}
            </Badge>
          ))}
        </div>

        {sourcesList.length > 0 ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 bg-white text-xs"
            onClick={handleOpenEvidence}
          >
            Inspect Evidence ({sourcesList.length})
          </Button>
        ) : null}
      </CardFooter>
    </Card>
  );
}
