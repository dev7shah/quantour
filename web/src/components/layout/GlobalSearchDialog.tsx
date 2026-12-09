"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Building2, Calendar, FileText, Globe, Search, TrendingUp, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useGlobalFilters } from "@/lib/filters";
import { useSystemCapabilities } from "@/lib/localMarket";
import { fetchUnifiedSearch, type UnifiedSearchResponse } from "@/lib/operations";

interface GlobalSearchDialogProps {
  open: boolean;
  onClose: () => void;
}

export function GlobalSearchDialog({ open, onClose }: GlobalSearchDialogProps) {
  const { buildHref } = useGlobalFilters();
  const { localMarketEnabled } = useSystemCapabilities();
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [data, setData] = useState<UnifiedSearchResponse | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed) {
      setData(null);
      setErrorMsg(null);
      return;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const res = await fetchUnifiedSearch(trimmed, 6, ctrl.signal);
        setData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setErrorMsg(err instanceof Error ? err.message : "Search request failed");
      } finally {
        setLoading(false);
      }
    }, 180);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [open, query]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Global Intelligence Search"
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/35 px-4 pt-16 backdrop-blur-[1px]"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-3xl overflow-hidden rounded-xl border border-[#dce3ed] bg-white shadow-xl">
        <div className="flex items-center gap-2 border-b border-[#e2e8f0] px-4 py-3">
          <Search className="size-4 shrink-0 text-slate-400" />
          <Input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search companies, Jio vs RIL, RBI series, corporate events, filings, or metrics..."
            aria-label="Unified search query"
            className="h-9 border-0 bg-transparent px-1 text-sm shadow-none focus-visible:ring-0"
          />
          <Button variant="ghost" size="icon" aria-label="Close global search" onClick={onClose} className="size-8 shrink-0">
            <X className="size-4" />
          </Button>
        </div>

        <div className="max-h-[70vh] space-y-4 overflow-y-auto p-4 text-xs">
          {!query.trim() && (
            <div className="space-y-2 text-slate-600">
              <div className="font-medium text-slate-800">Quick searches</div>
              <div className="flex flex-wrap gap-1.5">
                {["Reliance", "HDFC", "NPA", "Repo rate", "TRAI", "ARPU", "Dividend", "USD/INR"].map((hint) => (
                  <button
                    key={hint}
                    type="button"
                    onClick={() => setQuery(hint)}
                    className="rounded-md border border-[#dbe2ec] bg-[#f8fafc] px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                  >
                    {hint}
                  </button>
                ))}
              </div>
            </div>
          )}

          {loading && <div className="py-4 text-slate-500">Searching entities, instruments, series, and filing indexes…</div>}
          {errorMsg && <div className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-rose-800">{errorMsg}</div>}

          {data && data.disambiguations.length > 0 && (
            <div className="space-y-1.5 rounded-lg border border-amber-200 bg-amber-50 p-3">
              <div className="flex items-center gap-1.5 font-semibold text-amber-900">
                <AlertTriangle className="size-3.5" />
                Scope &amp; Entity Disambiguation
              </div>
              {data.disambiguations.map((d) => (
                <div key={d.topic} className="text-[11px] text-amber-950">
                  <span className="font-semibold">{d.topic}: </span>
                  <span>{d.message}</span>
                </div>
              ))}
            </div>
          )}

          {data && data.total_matches === 0 && !loading && (
            <div className="py-6 text-center text-slate-500">No matches found for &ldquo;{data.query}&rdquo;.</div>
          )}

          {data && data.results.companies_and_entities.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
                <Building2 className="size-3.5" />
                Companies &amp; Legal Entities
              </h3>
              <div className="grid gap-1.5 sm:grid-cols-2">
                {data.results.companies_and_entities.map((c) => (
                  <Link
                    key={`${c.source_domain}-${c.id}`}
                    href={c.source_domain === "corporate" ? buildHref("/corporate") : buildHref("/companies")}
                    onClick={onClose}
                    className="flex items-center justify-between rounded-md border border-[#e2e8f0] px-3 py-2 hover:bg-[#f8fafc]"
                  >
                    <div>
                      <div className="font-medium text-slate-900">{c.name}</div>
                      <div className="text-[11px] text-slate-500">{c.legal_name ?? c.id}</div>
                    </div>
                    <Badge variant="outline" className="text-[10px]">
                      {c.symbol || c.industry_id || c.entity_kind || c.source_domain}
                    </Badge>
                  </Link>
                ))}
              </div>
            </section>
          )}

          {data && localMarketEnabled && data.results.instruments.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
                <TrendingUp className="size-3.5" />
                Market Instruments
              </h3>
              <div className="grid gap-1.5 sm:grid-cols-2">
                {data.results.instruments.map((inst) => (
                  <Link
                    key={inst.symbol}
                    href={`/markets?symbol=${encodeURIComponent(inst.symbol)}`}
                    onClick={onClose}
                    className="flex items-center justify-between rounded-md border border-[#e2e8f0] px-3 py-2 hover:bg-[#f8fafc]"
                  >
                    <div>
                      <div className="font-mono font-semibold text-slate-900">{inst.symbol}</div>
                      <div className="text-[11px] text-slate-500">{inst.display_name}</div>
                    </div>
                    <Badge variant="secondary" className="text-[10px]">
                      {inst.exchange || inst.asset_class || "market"}
                    </Badge>
                  </Link>
                ))}
              </div>
            </section>
          )}

          {data && data.results.regulatory_series.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
                <Globe className="size-3.5" />
                RBI &amp; TRAI Regulatory Series
              </h3>
              <div className="space-y-1">
                {data.results.regulatory_series.map((s) => (
                  <Link
                    key={s.series_id}
                    href={s.category.includes("telecom") ? "/regulatory" : "/macro"}
                    onClick={onClose}
                    className="flex items-center justify-between rounded-md border border-[#e2e8f0] px-3 py-1.5 hover:bg-[#f8fafc]"
                  >
                    <div>
                      <span className="font-medium text-slate-900">{s.display_name}</span>
                      <span className="ml-2 font-mono text-[10px] text-slate-500">{s.series_id}</span>
                    </div>
                    <Badge variant="outline" className="text-[10px]">
                      {s.institution} · {s.observation_frequency}
                    </Badge>
                  </Link>
                ))}
              </div>
            </section>
          )}

          {data && data.results.corporate_events.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
                <Calendar className="size-3.5" />
                Corporate Disclosures
              </h3>
              <div className="space-y-1">
                {data.results.corporate_events.map((ev) => (
                  <Link
                    key={ev.event_id}
                    href={buildHref("/corporate")}
                    onClick={onClose}
                    className="flex items-center justify-between gap-2 rounded-md border border-[#e2e8f0] px-3 py-1.5 hover:bg-[#f8fafc]"
                  >
                    <div className="truncate font-medium text-slate-900">{ev.title ?? ev.event_id}</div>
                    <Badge variant="outline" className="shrink-0 text-[10px]">
                      {ev.entity_id ?? "corp"} · {ev.category ?? "event"}
                    </Badge>
                  </Link>
                ))}
              </div>
            </section>
          )}

          {data && data.results.documents.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
                <FileText className="size-3.5" />
                Filings &amp; Document Passages
              </h3>
              <div className="space-y-1.5">
                {data.results.documents.map((doc) => (
                  <Link
                    key={`${doc.index_domain}-${doc.chunk_id}`}
                    href={doc.index_domain === "corporate_disclosures" ? buildHref("/corporate") : buildHref("/analyst")}
                    onClick={onClose}
                    className="block rounded-md border border-[#e2e8f0] px-3 py-2 hover:bg-[#f8fafc]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-slate-900">{doc.title ?? doc.source_id}</span>
                      <span className="font-mono text-[10px] text-slate-500">{doc.index_domain}</span>
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[11px] text-slate-600">{doc.snippet}</p>
                  </Link>
                ))}
              </div>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
