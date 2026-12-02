"use client";

import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  FileSearch,
  Lock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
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
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import type {
  ReportArtifactModel,
  ReportClaimCitationModel,
  ReportClaimRecordModel,
  ReportObservationRecordModel,
  ReportSourceReferenceModel,
} from "@/lib/api/types";

export interface ReportValidationAndEvidenceProps {
  artifact: ReportArtifactModel;
  onRevalidate: () => void;
  isRevalidating: boolean;
  onSubmitReview: (reviewerName: string, notes: string, approved: boolean) => void;
  isSubmittingReview: boolean;
  reviewError?: string | null;
  inspectedClaim: ReportClaimRecordModel | null;
  onCloseClaimInspector: () => void;
}

export function reviewStateBadge(state: string) {
  if (state === "reviewed") {
    return (
      <Badge variant="success" className="gap-1">
        <CheckCircle2 className="size-3" />
        Human Reviewed
      </Badge>
    );
  }
  if (state === "validated") {
    return (
      <Badge variant="primary" className="gap-1">
        <ShieldCheck className="size-3" />
        Validated (Not Human-Reviewed)
      </Badge>
    );
  }
  if (state === "validation_failed") {
    return (
      <Badge variant="destructive" className="gap-1">
        <ShieldAlert className="size-3" />
        Validation Failed
      </Badge>
    );
  }
  return <Badge variant="warning">{state}</Badge>;
}

export function ReportValidationAndEvidence({
  artifact,
  onRevalidate,
  isRevalidating,
  onSubmitReview,
  isSubmittingReview,
  reviewError,
  inspectedClaim,
  onCloseClaimInspector,
}: ReportValidationAndEvidenceProps) {
  const val = artifact.validation;
  const [reviewerName, setReviewerName] = useState("");
  const [reviewNotes, setReviewNotes] = useState("");

  const linkedCitations: ReportClaimCitationModel[] = inspectedClaim
    ? (artifact.rag_citations ?? []).filter(
        (c) =>
          (inspectedClaim.cited_doc_ids ?? []).includes(c.citation_id) ||
          (inspectedClaim.evidence_chunk_ids ?? []).includes(c.chunk_id),
      )
    : [];

  const linkedSources: ReportSourceReferenceModel[] = inspectedClaim
    ? (artifact.source_references ?? []).filter((s) =>
        (inspectedClaim.cited_source_ids ?? []).includes(s.source_id),
      )
    : [];

  const linkedObservations: ReportObservationRecordModel[] = inspectedClaim
    ? (artifact.financial_observations ?? [])
        .filter((o) => {
          const coMatch =
            (inspectedClaim.company_ids ?? []).length === 0 ||
            (inspectedClaim.company_ids ?? []).includes(o.company_id);
          const periodMatch =
            !inspectedClaim.period_id || inspectedClaim.period_id === o.period_id;
          return coMatch && periodMatch && o.validation_status === "valid";
        })
        .slice(0, 12)
    : [];

  return (
    <>
      <div className="no-print grid gap-4 lg:grid-cols-2">
        {/* Automated Validation Scorecard */}
        <Card className="border-[#E2E8F0]">
          <CardHeader className="pb-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck className="size-4 text-[#1D4ED8]" />
                <CardTitle className="text-sm">Automated Claim &amp; Formula Verification</CardTitle>
              </div>
              {reviewStateBadge(val.review_state)}
            </div>
            <CardDescription className="text-xs">
              Independent Phase 8 verifier checks numbers, signs, units, periods, scopes, and `[DOC-k]` citations.
              Automated verification is strictly not human review.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div className="rounded border border-[#E2E8F0] bg-slate-50 px-2.5 py-2">
                <div className="text-[10px] font-medium text-[#475569] uppercase">Claims</div>
                <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums">
                  {val.verified_claims_count}/{val.total_claims_checked}
                </div>
              </div>
              <div className="rounded border border-[#E2E8F0] bg-slate-50 px-2.5 py-2">
                <div className="text-[10px] font-medium text-[#475569] uppercase">Numbers</div>
                <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums">
                  {val.numeric_checks_passed}/{val.numeric_checks_total}
                </div>
              </div>
              <div className="rounded border border-[#E2E8F0] bg-slate-50 px-2.5 py-2">
                <div className="text-[10px] font-medium text-[#475569] uppercase">Citations</div>
                <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums">
                  {val.citation_checks_valid}/{val.citation_checks_total}
                </div>
              </div>
              <div className="rounded border border-[#E2E8F0] bg-slate-50 px-2.5 py-2">
                <div className="text-[10px] font-medium text-[#475569] uppercase">Unsupported</div>
                <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums">
                  {val.unsupported_claims_count ?? 0}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              <Badge variant={val.unit_checks_passed ? "success" : "destructive"}>
                Units: {val.unit_checks_passed ? "Pass" : "Fail"}
              </Badge>
              <Badge variant={val.period_alignment_passed ? "success" : "destructive"}>
                Periods: {val.period_alignment_passed ? "Aligned" : "Error"}
              </Badge>
              <Badge variant={val.scope_compatibility_passed ? "success" : "destructive"}>
                Scopes: {val.scope_compatibility_passed ? "Isolated" : "Leak"}
              </Badge>
              <Badge variant={val.formula_checks_passed ? "success" : "destructive"}>
                Formulas: {val.formula_checks_passed ? "Pass" : "Mismatch"}
              </Badge>
              <Badge variant={(val.causal_violations_count ?? 0) === 0 ? "success" : "destructive"}>
                Causal Guard: {(val.causal_violations_count ?? 0) === 0 ? "Clean" : `${val.causal_violations_count} blocked`}
              </Badge>
            </div>

            {(val.findings ?? []).length > 0 ? (
              <div className="max-h-40 space-y-1.5 overflow-y-auto rounded border border-rose-200 bg-rose-50/70 p-2.5">
                <div className="text-[11px] font-semibold text-rose-900">
                  Validation Findings ({val.findings!.length})
                </div>
                {val.findings!.map((f, idx) => (
                  <div key={idx} className="text-[11px] text-rose-800">
                    <span className="font-mono font-semibold">[{f.code}]</span> ({f.section_key}): {f.message}
                  </div>
                ))}
              </div>
            ) : null}

            <div className="flex items-center justify-between pt-1">
              <span className="font-mono text-[11px] text-[#475569]">
                SHA-256: {artifact.content_sha256.slice(0, 16)}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={onRevalidate}
                disabled={isRevalidating}
                className="gap-1.5 text-xs"
              >
                <RefreshCw className={`size-3.5 ${isRevalidating ? "animate-spin" : ""}`} />
                {isRevalidating ? "Verifying..." : "Re-run Verification"}
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Human-in-the-Loop Analyst Review Governance */}
        <Card className="border-[#E2E8F0]">
          <CardHeader className="pb-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ClipboardCheck className="size-4 text-emerald-700" />
                <CardTitle className="text-sm">Analyst Review &amp; Approval Gate</CardTitle>
              </div>
              {val.human_review ? (
                <Badge variant="success">Signed Off</Badge>
              ) : (
                <Badge variant="outline">Awaiting Analyst</Badge>
              )}
            </div>
            <CardDescription className="text-xs">
              Reports failing automated checks are locked against approval. Record human sign-off separately from automated validation.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {!val.validation_passed ? (
              <div className="flex items-start gap-2 rounded border border-rose-200 bg-rose-50 px-3 py-2 text-rose-900">
                <Lock className="mt-0.5 size-3.5 shrink-0" />
                <span>
                  This artifact failed automated verification and cannot be marked <code>reviewed</code> or approved.
                </span>
              </div>
            ) : null}

            {val.human_review ? (
              <div className="space-y-1 rounded border border-emerald-200 bg-emerald-50/70 px-3 py-2.5 text-emerald-950">
                <div className="font-semibold">
                  Reviewed by {val.human_review.reviewer_name}
                </div>
                <div className="font-mono text-[11px] text-emerald-800">
                  {val.human_review.reviewed_at.slice(0, 19).replace("T", " ")} UTC
                </div>
                {val.human_review.notes ? (
                  <p className="text-[11px]">{val.human_review.notes}</p>
                ) : null}
              </div>
            ) : null}

            <div className="grid gap-2 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor="reviewer-name" className="text-[11px] font-medium text-[#475569]">
                  Analyst Name
                </label>
                <Input
                  id="reviewer-name"
                  placeholder="e.g., Research Analyst"
                  value={reviewerName}
                  onChange={(e) => setReviewerName(e.target.value)}
                  disabled={!val.validation_passed || isSubmittingReview}
                  className="h-8 text-xs"
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="review-notes" className="text-[11px] font-medium text-[#475569]">
                  Review Notes (Optional)
                </label>
                <Input
                  id="review-notes"
                  placeholder="Scope & sources checked"
                  value={reviewNotes}
                  onChange={(e) => setReviewNotes(e.target.value)}
                  disabled={!val.validation_passed || isSubmittingReview}
                  className="h-8 text-xs"
                />
              </div>
            </div>

            {reviewError ? (
              <div className="flex items-center gap-1.5 text-[11px] text-rose-700">
                <AlertTriangle className="size-3.5 shrink-0" />
                <span>{reviewError}</span>
              </div>
            ) : null}

            <div className="flex justify-end">
              <Button
                size="sm"
                onClick={() => onSubmitReview(reviewerName.trim(), reviewNotes.trim(), true)}
                disabled={!val.validation_passed || !reviewerName.trim() || isSubmittingReview}
                className="gap-1.5 text-xs"
              >
                <CheckCircle2 className="size-3.5" />
                {isSubmittingReview ? "Recording Review..." : "Record Human Review"}
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Claim Evidence Inspector Drawer */}
      <Sheet open={Boolean(inspectedClaim)} onOpenChange={(open) => !open && onCloseClaimInspector()}>
        <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle className="flex items-center gap-2 text-base">
              <FileSearch className="size-4 text-[#1D4ED8]" />
              Claim Evidence &amp; Grounding Audit
            </SheetTitle>
            <SheetDescription className="text-xs">
              Traceable DuckDB observations, source PDFs, and retrieved document passages backing the selected claim.
            </SheetDescription>
          </SheetHeader>

          {inspectedClaim ? (
            <div className="space-y-4 px-4 pb-6 text-xs">
              <div className="space-y-1.5 rounded border border-[#E2E8F0] bg-slate-50 p-3">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <Badge variant="outline" className="font-mono text-[10px]">
                    {inspectedClaim.claim_id} &middot; {inspectedClaim.claim_type}
                  </Badge>
                  <Badge variant={inspectedClaim.verified ? "success" : "destructive"}>
                    {inspectedClaim.verified ? "Claim Verified" : "Verification Issue"}
                  </Badge>
                </div>
                <p className="leading-relaxed text-[#0F172A]">{inspectedClaim.statement}</p>
                {(inspectedClaim.numeric_tokens_checked ?? []).length > 0 ? (
                  <div className="font-mono text-[11px] text-[#475569]">
                    Checked numbers: {inspectedClaim.numeric_tokens_checked!.join(", ")}
                  </div>
                ) : null}
                {(inspectedClaim.issues ?? []).length > 0 ? (
                  <div className="space-y-0.5 text-rose-700">
                    {inspectedClaim.issues!.map((iss, i) => (
                      <div key={i}>&bull; {iss}</div>
                    ))}
                  </div>
                ) : null}
              </div>

              {linkedCitations.length > 0 ? (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                    Cited RAG Document Passages ({linkedCitations.length})
                  </h4>
                  {linkedCitations.map((cit) => (
                    <div
                      key={cit.chunk_id}
                      className="space-y-1 rounded border border-emerald-200 bg-emerald-50/50 p-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <span className="font-mono font-semibold text-emerald-900">
                          [{cit.citation_id}] {cit.source_id} &middot; {cit.page_range_label}
                        </span>
                        <Badge variant="outline" className="text-[10px]">
                          {cit.extraction_quality_status}
                        </Badge>
                      </div>
                      <div className="text-[11px] font-medium text-[#0F172A]">
                        {cit.document_title} ({cit.reporting_period})
                      </div>
                      <p className="text-[11px] leading-relaxed text-[#334155]">{cit.excerpt}</p>
                    </div>
                  ))}
                </div>
              ) : null}

              {linkedSources.length > 0 ? (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                    Primary Source References ({linkedSources.length})
                  </h4>
                  {linkedSources.map((src, i) => (
                    <div
                      key={`${src.source_id}-${i}`}
                      className="space-y-1 rounded border border-[#E2E8F0] bg-white p-2.5"
                    >
                      <div className="font-mono text-[11px] font-semibold text-[#1D4ED8]">
                        {src.source_id}
                      </div>
                      <div className="font-medium text-[#0F172A]">{src.title || src.publisher}</div>
                      <div className="text-[11px] text-[#475569]">
                        {src.publisher} {src.publication_date ? `• ${src.publication_date}` : ""}
                        {src.page_number ? ` • p.${src.page_number}` : ""}
                      </div>
                      {src.sha256_checksum ? (
                        <div className="font-mono text-[10px] text-[#64748B]">
                          SHA-256: {src.sha256_checksum.slice(0, 20)}...
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              ) : null}

              {linkedObservations.length > 0 ? (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
                    Audited DuckDB Observations ({linkedObservations.length})
                  </h4>
                  <div className="overflow-x-auto rounded border border-[#E2E8F0]">
                    <table className="w-full text-[11px]">
                      <thead className="bg-slate-50 text-left text-[#475569]">
                        <tr>
                          <th className="px-2 py-1.5">Company</th>
                          <th className="px-2 py-1.5">Metric</th>
                          <th className="px-2 py-1.5">Period</th>
                          <th className="px-2 py-1.5 text-right">Value</th>
                          <th className="px-2 py-1.5">Source</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E2E8F0]">
                        {linkedObservations.map((obs, idx) => (
                          <tr key={idx}>
                            <td className="px-2 py-1 font-medium">{obs.company_name}</td>
                            <td className="px-2 py-1">{obs.metric_id}</td>
                            <td className="px-2 py-1 font-mono">{obs.period_id}</td>
                            <td className="px-2 py-1 text-right font-mono tabular-nums">
                              {obs.value ?? "NULL"}
                            </td>
                            <td className="px-2 py-1 font-mono text-[10px] text-[#475569]">
                              {obs.source_id ?? "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </SheetContent>
      </Sheet>
    </>
  );
}
