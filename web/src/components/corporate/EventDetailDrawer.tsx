"use client";

import { ExternalLink, FileText, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { CorporateEventDetailResponse } from "@/lib/corporate";

export function EventDetailDrawer({
  detail,
  onClose,
}: {
  detail: CorporateEventDetailResponse | null;
  onClose: () => void;
}) {
  if (!detail) return null;
  const { event, sources, documents, market_reaction: rx } = detail;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/70 backdrop-blur-xs"
      role="dialog"
      aria-label="Corporate Event Detail"
    >
      <div className="flex h-full w-full max-w-2xl flex-col overflow-y-auto border-l border-[#e2e8f0] bg-white p-6 text-slate-900 shadow-2xl">
        <div className="flex items-start justify-between gap-4 border-b border-[#e2e8f0] pb-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="border-blue-300 text-[#1D4ED8]">
                {event.entity_id.toUpperCase()}
              </Badge>
              <Badge variant="outline" className="border-[#cbd5e1] text-slate-700">
                {event.primary_category}
              </Badge>
              <Badge variant="outline" className="border-amber-500/40 text-amber-700">
                {event.materiality}
              </Badge>
            </div>
            <h2 className="text-lg font-semibold text-[#111d31]">{event.canonical_title}</h2>
            <p className="text-xs text-slate-600">
              Published (Exchange): {event.publication_timestamp_exchange} · Reconciled from{" "}
              {event.source_count} source(s) [{event.dedup_match_reason}]
            </p>
          </div>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close event drawer">
            <X className="h-4 w-4" />
          </Button>
        </div>

        <div className="mt-5 space-y-6">
          {rx && (
            <section className="rounded-lg border border-[#e2e8f0] bg-white shadow-none p-4">
              <h3 className="text-sm font-semibold text-[#1D4ED8]">Event-Window Market Reaction</h3>
              <p className="mt-1 text-xs text-slate-600">{rx.attribution_note}</p>
              {rx.data_available ? (
                <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                  <div>
                    <div className="text-slate-600">Session</div>
                    <div className="font-mono text-slate-900">{rx.effective_session_date}</div>
                  </div>
                  <div>
                    <div className="text-slate-600">T0 Return</div>
                    <div className="font-mono text-slate-900">
                      {rx.t0_return_pct !== null && rx.t0_return_pct !== undefined
                        ? `${rx.t0_return_pct >= 0 ? "+" : ""}${rx.t0_return_pct.toFixed(2)}%`
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-600">T+5 Return</div>
                    <div className="font-mono text-slate-900">
                      {rx.t5_return_pct !== null && rx.t5_return_pct !== undefined
                        ? `${rx.t5_return_pct >= 0 ? "+" : ""}${rx.t5_return_pct.toFixed(2)}%`
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-600">Excess vs {rx.benchmark_symbol}</div>
                    <div className="font-mono text-emerald-700">
                      {rx.excess_t5_return_pct !== null && rx.excess_t5_return_pct !== undefined
                        ? `${rx.excess_t5_return_pct >= 0 ? "+" : ""}${rx.excess_t5_return_pct.toFixed(2)}%`
                        : "—"}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="mt-2 text-xs text-slate-600">
                  Cached OHLCV bars unavailable around {rx.effective_session_date}.
                </p>
              )}
            </section>
          )}

          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-[#111d31]">
              Linked Raw Source Disclosures ({sources.length})
            </h3>
            {sources.map((src) => (
              <div
                key={src.announcement_id}
                className="rounded-lg border border-[#e2e8f0] bg-[#f8fafc] p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[#1D4ED8]">
                    {src.provider} ({src.exchange})
                  </span>
                  <span className="text-slate-600">{src.publication_timestamp_exchange}</span>
                </div>
                <p className="mt-1 font-medium text-slate-900">{src.original_title}</p>
                {src.original_description && (
                  <p className="mt-1 text-slate-700">{src.original_description}</p>
                )}
                {src.source_url && (
                  <a
                    href={src.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-2 inline-flex items-center gap-1 text-[#1D4ED8] hover:underline"
                  >
                    Official Filing Link <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            ))}
          </section>

          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-[#111d31]">
              Associated Documents ({documents.length})
            </h3>
            {documents.length === 0 ? (
              <p className="text-xs text-slate-600">No downloadable attachment documents linked.</p>
            ) : (
              documents.map((doc) => (
                <div
                  key={doc.document_id}
                  className="flex items-center justify-between rounded-lg border border-[#e2e8f0] bg-[#f8fafc] p-3 text-xs"
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2 font-medium text-slate-900">
                      <FileText className="h-3.5 w-3.5 text-[#1D4ED8]" />
                      <span>{doc.title}</span>
                    </div>
                    <div className="text-slate-600">
                      {doc.file_format.toUpperCase()} · Status: {doc.lifecycle_status} · Chunks:{" "}
                      {doc.chunk_count} · Page numbers: {doc.has_page_numbers ? "Yes" : "No (non-PDF)"}
                    </div>
                  </div>
                  {doc.source_url && (
                    <a
                      href={doc.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="shrink-0 text-[#1D4ED8] hover:underline"
                    >
                      Open
                    </a>
                  )}
                </div>
              ))
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
