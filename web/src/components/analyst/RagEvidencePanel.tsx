"use client";

import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  Layers,
  ShieldAlert,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  AnalystAnswerSectionsModel,
  RetrievalConflictModel,
  RetrievalMetadataModel,
  RetrievedEvidenceChunkModel,
} from "@/lib/api/types";
import { getCompanyColor } from "@/lib/constants";

export interface RagEvidencePanelProps {
  evidence: RetrievedEvidenceChunkModel[];
  metadata?: RetrievalMetadataModel | null;
  answerSections?: AnalystAnswerSectionsModel | null;
  conflicts?: RetrievalConflictModel[];
}

export function RagEvidencePanel({
  evidence,
  metadata,
  answerSections,
  conflicts: explicitConflicts,
}: RagEvidencePanelProps) {
  const [expandedChunks, setExpandedChunks] = useState<Record<string, boolean>>({});
  const conflicts = explicitConflicts ?? metadata?.conflicts ?? [];
  const numFacts = answerSections?.verified_numerical_facts ?? [];
  const qualDisclosures = answerSections?.qualitative_disclosures ?? [];
  const hypLimitations = answerSections?.hypotheses_and_limitations ?? [];

  const toggleChunk = (chunkId: string) => {
    setExpandedChunks((prev) => ({ ...prev, [chunkId]: !prev[chunkId] }));
  };

  const hasSections =
    numFacts.length > 0 || qualDisclosures.length > 0 || hypLimitations.length > 0;

  if (evidence.length === 0 && !hasSections && conflicts.length === 0) {
    return null;
  }

  return (
    <div className="space-y-3" data-testid="rag-evidence-panel">
      {/* Structured Separation of SQL Facts vs Disclosed Commentary vs Caveats (R8) */}
      {hasSections ? (
        <div className="grid gap-2.5 md:grid-cols-3">
          {numFacts.length > 0 ? (
            <div className="rounded-md border border-emerald-200 bg-emerald-50/40 p-3">
              <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-900">
                Observed Financials (Verified SQL)
              </div>
              <ul className="space-y-1 text-xs leading-relaxed text-[#0F172A]">
                {numFacts.map((fact, idx) => (
                  <li key={idx}>{fact}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {qualDisclosures.length > 0 ? (
            <div className="rounded-md border border-blue-200 bg-blue-50/35 p-3 md:col-span-2">
              <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-blue-900">
                Disclosed Qualitative Context & Management Commentary
              </div>
              <ul className="space-y-1.5 text-xs leading-relaxed text-[#0F172A]">
                {qualDisclosures.map((pt, idx) => (
                  <li key={idx}>{pt}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Retrieval Mode, Traceability & Conflict Warnings */}
      {metadata ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-[11px] text-[#475569]">
          <div className="flex flex-wrap items-center gap-1.5">
            <Layers className="size-3.5 text-[#1D4ED8]" />
            <span className="font-semibold text-[#0F172A]">Retrieval Trace:</span>
            <Badge variant="outline" className="bg-white font-mono text-[10px]">
              mode={metadata.retrieval_mode}
            </Badge>
            {metadata.embedding_model_id ? (
              <Badge variant="outline" className="bg-white font-mono text-[10px]">
                model={metadata.embedding_model_id}
              </Badge>
            ) : null}
            <span className="font-mono">
              candidates={metadata.total_candidates_after_filter} · deduped={metadata.duplicates_removed} ·{" "}
              {metadata.latency_ms.toFixed(1)} ms
            </span>
          </div>
          {metadata.index_version ? (
            <span className="font-mono text-[10px] text-[#64748B]">
              idx:{metadata.index_version}
            </span>
          ) : null}
        </div>
      ) : null}

      {conflicts.length > 0 ? (
        <div className="space-y-1.5">
          {conflicts.map((conflict, idx) => (
            <div
              key={`${conflict.conflict_type}-${idx}`}
              className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50/60 px-3 py-2 text-xs text-amber-950"
            >
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-700" />
              <div className="space-y-0.5">
                <div className="font-mono text-[10px] font-semibold uppercase tracking-wider text-amber-800">
                  {conflict.conflict_type} ({(conflict.citation_ids ?? []).join(", ")})
                </div>
                <p>{conflict.message}</p>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {/* Supporting Document Excerpts with Page References & Quality Badges */}
      {evidence.length > 0 ? (
        <div className="space-y-2">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
            Retrieved Supporting Passages ({evidence.length})
          </div>
          <div className="space-y-2">
            {evidence.map((chunk) => {
              const isExpanded = Boolean(expandedChunks[chunk.chunk_id]);
              return (
                <div
                  key={chunk.chunk_id}
                  className="rounded-md border border-[#E2E8F0] bg-white p-3 transition-colors hover:border-[#CBD5E1]"
                  data-testid={`rag-chunk-${chunk.citation_id}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge className="bg-[#0F172A] font-mono text-[10px] text-white">
                        {chunk.citation_id}
                      </Badge>
                      <span
                        className="inline-block size-2 rounded-full"
                        style={{ backgroundColor: getCompanyColor(chunk.company_id) }}
                        aria-hidden="true"
                      />
                      <span className="text-xs font-semibold text-[#0F172A]">
                        {chunk.company_name}
                      </span>
                      <Badge variant="outline" className="font-mono text-[10px]">
                        {chunk.reporting_period} · {chunk.page_range_label}
                      </Badge>
                      <Badge variant="outline" className="font-mono text-[10px]">
                        scope:{chunk.reporting_scope}
                      </Badge>
                      {chunk.is_management_commentary ? (
                        <Badge variant="secondary" className="text-[10px]">
                          Commentary
                        </Badge>
                      ) : null}
                      {chunk.contains_forward_looking ? (
                        <Badge variant="warning" className="text-[10px]">
                          Forward-Looking
                        </Badge>
                      ) : null}
                      {chunk.extraction_quality_status !== "good" ? (
                        <Badge variant="destructive" className="gap-1 text-[10px]">
                          <ShieldAlert className="size-2.5" />
                          {chunk.extraction_quality_status}
                        </Badge>
                      ) : null}
                    </div>

                    <div className="flex items-center gap-1.5 font-mono text-[10px] text-[#64748B]">
                      <span>RRF {chunk.rrf_score.toFixed(4)}</span>
                      {chunk.bm25_rank ? <span>· BM25 #{chunk.bm25_rank}</span> : null}
                      {chunk.vector_rank ? <span>· Vec #{chunk.vector_rank}</span> : null}
                    </div>
                  </div>

                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-[#475569]">
                    <FileText className="size-3 text-[#1D4ED8]" />
                    <span className="font-medium text-[#334155]">{chunk.title}</span>
                    <span>·</span>
                    <span className="font-mono">{chunk.section_heading}</span>
                    {chunk.publication_date ? (
                      <>
                        <span>·</span>
                        <span>Published {chunk.publication_date}</span>
                      </>
                    ) : null}
                  </div>

                  <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-[#0F172A]">
                    {isExpanded ? chunk.text : chunk.excerpt}
                  </p>

                  {(chunk.evidence_warnings ?? []).length > 0 ? (
                    <ul className="mt-1.5 space-y-0.5 text-[11px] text-amber-800">
                      {(chunk.evidence_warnings ?? []).map((w, wi) => (
                        <li key={wi}>• {w}</li>
                      ))}
                    </ul>
                  ) : null}

                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[#F1F5F9] pt-2">
                    <span className="font-mono text-[10px] text-[#64748B]">
                      {chunk.source_id} · {chunk.chunk_id}
                    </span>
                    <div className="flex items-center gap-2">
                      {chunk.text.length > chunk.excerpt.length ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-6 px-2 text-[11px]"
                          onClick={() => toggleChunk(chunk.chunk_id)}
                        >
                          {isExpanded ? (
                            <>
                              Collapse <ChevronUp className="ml-1 size-3" />
                            </>
                          ) : (
                            <>
                              Full Passage <ChevronDown className="ml-1 size-3" />
                            </>
                          )}
                        </Button>
                      ) : null}
                      {chunk.document_url ? (
                        <a
                          href={chunk.document_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] font-medium text-[#1D4ED8] hover:underline"
                        >
                          Source PDF <ExternalLink className="size-3" />
                        </a>
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}
