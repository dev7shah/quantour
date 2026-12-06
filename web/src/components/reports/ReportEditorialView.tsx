"use client";

import { Download, Eye, Quote, ShieldAlert, TrendingDown, TrendingUp } from "lucide-react";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  DiagnosticMessageModel,
  ReportArtifactModel,
  ReportClaimRecordModel,
  ReportTableSpecModel,
} from "@/lib/api/types";
import { ReportChartCard } from "./ReportChartCard";
import { reviewStateBadge } from "./ReportValidationAndEvidence";

export interface ReportEditorialViewProps {
  artifact: ReportArtifactModel;
  onInspectClaim: (claim: ReportClaimRecordModel) => void;
  onDownloadTableCsv: (table: ReportTableSpecModel) => void;
}

function formatTableCell(val: unknown, hint?: string | null): string {
  if (val === null || val === undefined || val === "") return "N/A";
  if (typeof val === "boolean") return val ? "Yes" : "No";
  if (typeof val === "number") {
    if (hint === "inr_cr") return `₹${val.toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} Cr`;
    if (hint === "inr") return `₹${val.toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
    if (hint === "pct") return `${val.toFixed(2)}%`;
    if (hint === "pp") return `${val >= 0 ? "+" : ""}${val.toFixed(2)} pp`;
    if (hint === "millions") return `${val.toFixed(2)}M`;
    if (hint === "integer") return `${Math.round(val).toLocaleString("en-US")}`;
    if (hint === "hhi") return val.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    return val.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  return String(val);
}

export function ReportEditorialView({
  artifact,
  onInspectClaim,
  onDownloadTableCsv,
}: ReportEditorialViewProps) {
  const apiDiagnostics: DiagnosticMessageModel[] = (artifact.diagnostics ?? []).map((d) => ({
    code: d.code,
    severity: d.severity,
    message: d.message,
    details: (d.details ?? {}) as DiagnosticMessageModel["details"],
  }));

  return (
    <article
      aria-label={artifact.report_title}
      className="print-report rounded-lg border border-[#CBD5E1] bg-white px-6 py-7 shadow-xs sm:px-10 sm:py-9"
    >
      {/* Publication Masthead */}
      <header className="border-b-2 border-[#0F172A] pb-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] font-bold tracking-widest text-[#1D4ED8] uppercase">
            Quantour Research Publication &middot;{" "}
            {artifact.report_type.replaceAll("_", " ")}
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {reviewStateBadge(artifact.validation.review_state)}
            <Badge variant="outline" className="font-mono text-[10px]">
              {artifact.generation_metadata.synthesis_mode_effective}
            </Badge>
          </div>
        </div>

        <h2 className="font-editorial mt-2 text-2xl font-bold tracking-tight text-[#0F172A] sm:text-3xl">
          {artifact.report_title}
        </h2>
        <p className="mt-1 text-sm text-[#475569]">{artifact.subtitle}</p>

        <div className="mt-4 grid gap-2 rounded border border-[#E2E8F0] bg-[#F8FAFC] px-3.5 py-2.5 text-[11px] sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <div className="text-[10px] font-semibold text-[#64748B] uppercase">Report ID</div>
            <div className="font-mono text-[#0F172A]">{artifact.report_id}</div>
          </div>
          <div>
            <div className="text-[10px] font-semibold text-[#64748B] uppercase">Dataset Hash</div>
            <div className="font-mono text-[#0F172A]">{artifact.dataset_version}</div>
          </div>
          <div>
            <div className="text-[10px] font-semibold text-[#64748B] uppercase">RAG Index</div>
            <div className="font-mono text-[#0F172A]">
              {artifact.index_version ?? "Not Applied"}
            </div>
          </div>
          <div>
            <div className="text-[10px] font-semibold text-[#64748B] uppercase">Claims Verified</div>
            <div className="font-mono font-semibold text-[#0F172A]">
              {artifact.validation.verified_claims_count}/{artifact.validation.total_claims_checked}
            </div>
          </div>
          <div>
            <div className="text-[10px] font-semibold text-[#64748B] uppercase">Generated</div>
            <div className="font-mono text-[#0F172A]">
              {artifact.generated_at.slice(0, 19).replace("T", " ")} UTC
            </div>
          </div>
        </div>
      </header>

      {/* Executive Summary Banner */}
      <section className="mt-6 rounded-r-md border-l-4 border-[#1D4ED8] bg-[#F8FAFC] px-4 py-3.5">
        <div className="text-[11px] font-bold tracking-wider text-[#1D4ED8] uppercase">
          Executive Summary
        </div>
        <p className="mt-1.5 text-sm leading-relaxed text-[#0F172A]">
          {artifact.executive_summary_text}
        </p>
      </section>

      {/* Material Changes Prioritization */}
      {(artifact.material_changes ?? []).length > 0 ? (
        <section className="mt-6 space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="font-editorial text-lg font-bold text-[#0F172A]">
              Prioritized Material Changes &amp; Governance Triggers ({artifact.material_changes!.length})
            </h3>
            <span className="text-[11px] text-[#64748B]">
              Heuristic materiality thresholds &ne; statistical significance test
            </span>
          </div>

          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {artifact.material_changes!.slice(0, 9).map((mc) => (
              <div
                key={mc.change_id}
                className="print-avoid-break rounded-md border border-[#E2E8F0] bg-white p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[#0F172A]">
                    {mc.company_name} &middot; {mc.metric_name}
                  </span>
                  <Badge
                    variant={
                      mc.severity === "high"
                        ? "destructive"
                        : mc.severity === "medium"
                          ? "warning"
                          : "default"
                    }
                    className="font-mono text-[10px]"
                  >
                    {mc.severity.toUpperCase()} ({mc.priority_score})
                  </Badge>
                </div>
                <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-snug text-[#334155]">
                  {mc.direction === "up" ? (
                    <TrendingUp className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
                  ) : mc.direction === "down" ? (
                    <TrendingDown className="mt-0.5 size-3.5 shrink-0 text-rose-600" />
                  ) : (
                    <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
                  )}
                  <span>{mc.summary}</span>
                </p>
                <div className="mt-2 font-mono text-[10px] text-[#64748B]">
                  {mc.comparison_period} &rarr; {mc.current_period} &middot; {mc.threshold_applied}
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {/* Ordered Research Sections */}
      <div className="mt-8 space-y-8">
        {(artifact.sections ?? []).map((sec) => (
          <section
            key={sec.section_key}
            id={`section-${sec.section_key}`}
            className="border-t border-[#E2E8F0] pt-6"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-editorial text-xl font-bold text-[#0F172A]">
                {String(sec.order).padStart(2, "0")}. {sec.title}
              </h3>
              <Badge
                variant={
                  sec.status === "ok"
                    ? "success"
                    : sec.status === "partial_data"
                      ? "warning"
                      : "destructive"
                }
              >
                {sec.status.replaceAll("_", " ")}
              </Badge>
            </div>

            <p className="mt-2 text-sm leading-relaxed text-[#334155]">{sec.summary}</p>

            {sec.status === "insufficient_data" || sec.status === "not_applicable" ? (
              <div className="mt-3 rounded border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900">
                <strong>Explicit Insufficient-Data Disclosure:</strong> {sec.summary}
              </div>
            ) : null}

            {(sec.observed_facts ?? []).length > 0 ? (
              <div className="mt-4 space-y-2">
                <div className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                  Observed Financial Facts (Click to Inspect Evidence)
                </div>
                <ul className="space-y-1.5">
                  {sec.observed_facts!.map((cl) => (
                    <li
                      key={cl.claim_id}
                      className="group flex items-start justify-between gap-2 rounded border border-transparent bg-slate-50/70 px-3 py-2 text-xs leading-relaxed text-[#0F172A] hover:border-[#CBD5E1] hover:bg-slate-50"
                    >
                      <span>{cl.statement}</span>
                      <button
                        type="button"
                        onClick={() => onInspectClaim(cl)}
                        className="no-print inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border border-[#CBD5E1] bg-white px-2 py-0.5 font-mono text-[10px] text-[#1D4ED8] hover:bg-blue-50"
                      >
                        <Eye className="size-3" />
                        Audit
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {(sec.management_commentary ?? []).length > 0 ? (
              <div className="print-avoid-break mt-4 rounded-md border border-emerald-200 bg-emerald-50/40 p-3.5">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-emerald-900 uppercase">
                  <Quote className="size-3.5" />
                  Attributed Management &amp; Regulatory Disclosures (RAG Evidence)
                </div>
                <ul className="mt-2 space-y-2">
                  {sec.management_commentary!.map((cl) => (
                    <li
                      key={cl.claim_id}
                      className="flex items-start justify-between gap-2 text-xs leading-relaxed text-emerald-950"
                    >
                      <span>{cl.statement}</span>
                      <button
                        type="button"
                        onClick={() => onInspectClaim(cl)}
                        className="no-print inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border border-emerald-300 bg-white px-2 py-0.5 font-mono text-[10px] text-emerald-800 hover:bg-emerald-50"
                      >
                        <Eye className="size-3" />
                        {(cl.cited_doc_ids ?? []).join(", ") || "Passage"}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {(sec.analytical_interpretation ?? []).length > 0 ? (
              <div className="mt-4 space-y-1.5">
                <div className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                  Analytical Takeaways &amp; Isolated Scope References
                </div>
                <ul className="space-y-1.5">
                  {sec.analytical_interpretation!.map((cl) => (
                    <li
                      key={`${cl.claim_id}-${cl.scope_group ?? ""}`}
                      className="flex items-start justify-between gap-2 rounded border border-blue-100 bg-blue-50/40 px-3 py-2 text-xs text-[#1E3A8A]"
                    >
                      <span>{cl.statement}</span>
                      <button
                        type="button"
                        onClick={() => onInspectClaim(cl)}
                        className="no-print inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border border-blue-200 bg-white px-2 py-0.5 font-mono text-[10px] text-[#1D4ED8] hover:bg-blue-50"
                      >
                        <Eye className="size-3" />
                        Audit
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {(sec.charts ?? []).length > 0 ? (
              <div className="mt-4 grid gap-4">
                {sec.charts!.map((ch) => (
                  <ReportChartCard key={ch.chart_id} chart={ch} />
                ))}
              </div>
            ) : null}

            {(sec.tables ?? []).map((tbl) => (
              <div key={tbl.table_id} className="print-avoid-break mt-4 space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-semibold text-[#0F172A]">{tbl.title}</h4>
                    {tbl.subtitle ? (
                      <p className="text-[11px] text-[#475569]">{tbl.subtitle}</p>
                    ) : null}
                  </div>
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => onDownloadTableCsv(tbl)}
                    className="no-print gap-1 text-[11px]"
                  >
                    <Download className="size-3" />
                    CSV
                  </Button>
                </div>

                <div className="overflow-x-auto rounded border border-[#E2E8F0]">
                  <table className="w-full text-xs">
                    <thead className="bg-[#F8FAFC] text-[11px] text-[#475569]">
                      <tr>
                        {(tbl.columns ?? []).map((col) => (
                          <th
                            key={col.key}
                            className={`border-b border-[#E2E8F0] px-2.5 py-2 font-semibold ${
                              col.align === "right"
                                ? "text-right"
                                : col.align === "center"
                                  ? "text-center"
                                  : "text-left"
                            }`}
                          >
                            {col.label}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E2E8F0]">
                      {(tbl.rows ?? []).map((row, rIdx) => (
                        <tr key={rIdx} className="hover:bg-slate-50/70">
                          {(tbl.columns ?? []).map((col) => (
                            <td
                              key={col.key}
                              className={`px-2.5 py-1.5 ${
                                col.align === "right"
                                  ? "text-right font-mono tabular-nums"
                                  : col.align === "center"
                                    ? "text-center"
                                    : "text-left"
                              }`}
                            >
                              {formatTableCell(row[col.key], col.format_hint)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {(tbl.notes ?? []).length > 0 ? (
                  <div className="space-y-0.5 text-[11px] text-[#64748B]">
                    {tbl.notes!.map((n, nIdx) => (
                      <div key={nIdx}>&bull; {n}</div>
                    ))}
                  </div>
                ) : null}
              </div>
            ))}

            {(sec.limitations ?? []).length > 0 ? (
              <div className="mt-4 rounded border border-amber-200 bg-amber-50/50 px-3.5 py-2.5 text-[11px] text-amber-950">
                <span className="font-semibold">Section Caveats:</span>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  {sec.limitations!.map((lim, i) => (
                    <li key={i}>{lim}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </section>
        ))}
      </div>

      {/* Appendix & Global Diagnostics */}
      {(artifact.methodology_appendix ?? []).length > 0 ? (
        <section className="mt-8 border-t-2 border-[#0F172A] pt-5">
          <h3 className="font-editorial text-lg font-bold text-[#0F172A]">
            Methodology Appendix &amp; Scope Boundaries
          </h3>
          <div className="mt-3 overflow-x-auto rounded border border-[#E2E8F0]">
            <table className="w-full text-xs">
              <thead className="bg-[#F8FAFC] text-left text-[11px] text-[#475569]">
                <tr>
                  <th className="border-b border-[#E2E8F0] px-2.5 py-2">Topic</th>
                  <th className="border-b border-[#E2E8F0] px-2.5 py-2">Formula</th>
                  <th className="border-b border-[#E2E8F0] px-2.5 py-2">Scope Isolation Rule</th>
                  <th className="border-b border-[#E2E8F0] px-2.5 py-2">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {artifact.methodology_appendix!.map((m, i) => (
                  <tr key={i}>
                    <td className="px-2.5 py-1.5 font-medium text-[#0F172A]">{m.topic}</td>
                    <td className="px-2.5 py-1.5 font-mono text-[11px] text-[#1D4ED8]">
                      {m.formula}
                    </td>
                    <td className="px-2.5 py-1.5 text-[#334155]">{m.scope_rule}</td>
                    <td className="px-2.5 py-1.5 text-[#475569]">{m.notes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <div className="mt-6">
        <DiagnosticsPanel
          title="Report-Level Comparability Diagnostics & Analytical Limitations"
          diagnostics={apiDiagnostics}
          limitations={artifact.limitations ?? []}
          defaultExpanded={false}
        />
      </div>
    </article>
  );
}
