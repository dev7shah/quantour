"use client";

import { useMemo, useState, type FormEvent } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileSearch,
  Filter,
  Search,
} from "lucide-react";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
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
import { useRagCoverage, useRagSearch } from "@/lib/api/queries";
import type {
  RagSearchRequest,
  RagSearchResponse,
  RagSourceCoverageItem,
} from "@/lib/api/types";
import { RagEvidencePanel } from "./RagEvidencePanel";

const SAMPLE_DOC_QUERIES = [
  "Vodafone Idea turnaround momentum and Aditya Birla equity infusion",
  "Jio AirFiber UBR fixed wireless broadband strategy",
  "Bharti Airtel 5G rollout smartphone net additions tariff ARPU",
  "TRAI September 2026 5G FWA UBR M2M cellular connections",
];

export interface RagSearchTabProps {
  industryId: string;
}

export function RagSearchTab({ industryId }: RagSearchTabProps) {
  const [query, setQuery] = useState("");
  const [companyFilter, setCompanyFilter] = useState<string>("all");
  const [periodFilter, setPeriodFilter] = useState<string>("all");
  const [docTypeFilter, setDocTypeFilter] = useState<string>("all");
  const [mode, setMode] = useState<NonNullable<RagSearchRequest["mode"]>>("auto");
  const [onlyCommentary, setOnlyCommentary] = useState(false);
  const [excludeOcrNoisy, setExcludeOcrNoisy] = useState(false);
  const [showCoverage, setShowCoverage] = useState(true);
  const [lastResult, setLastResult] = useState<RagSearchResponse | null>(null);

  const searchMutation = useRagSearch({
    onSuccess: (data) => {
      setLastResult(data);
    },
  });

  const { data: coverageData, isLoading: coverageLoading } = useRagCoverage({
    industry_id: industryId,
  });

  const runSearch = (rawQuery: string) => {
    const clean = rawQuery.trim();
    if (clean.length < 2 || searchMutation.isPending) return;
    setQuery(clean);
    searchMutation.mutate({
      query: clean,
      industry_id: industryId,
      company_ids: companyFilter === "all" ? [] : [companyFilter],
      period_ids: periodFilter === "all" ? [] : [periodFilter],
      document_types: docTypeFilter === "all" ? [] : [docTypeFilter],
      mode,
      top_k: 6,
      exclude_disclaimers: true,
      exclude_ocr_noisy: excludeOcrNoisy,
      only_management_commentary: onlyCommentary,
      use_reranker: false,
    });
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    runSearch(query);
  };

  const coverageColumns = useMemo<ColumnDef<RagSourceCoverageItem>[]>(
    () => [
      {
        accessorKey: "company_name",
        header: "Entity",
        cell: ({ row }) => (
          <span className="text-xs font-medium text-[#0F172A]">
            {row.original.company_name}
          </span>
        ),
      },
      {
        accessorKey: "period_id",
        header: "Period",
        cell: ({ row }) => (
          <span className="font-mono text-xs">{row.original.period_id}</span>
        ),
      },
      {
        accessorKey: "source_type",
        header: "Doc Type",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#475569]">
            {row.original.source_type}
          </span>
        ),
      },
      {
        accessorKey: "title",
        header: "Official Filing Title",
        cell: ({ row }) => (
          <div className="max-w-xs truncate text-xs text-[#0F172A]" title={row.original.title}>
            {row.original.document_url ? (
              <a
                href={row.original.document_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 hover:text-[#1D4ED8] hover:underline"
              >
                <span className="truncate">{row.original.title}</span>
                <ExternalLink className="size-3 shrink-0" />
              </a>
            ) : (
              row.original.title
            )}
          </div>
        ),
      },
      {
        accessorKey: "extraction_status",
        header: "Quality Status",
        cell: ({ row }) => {
          const st = row.original.extraction_status;
          const variant =
            st === "extracted"
              ? "success"
              : st === "partial_quality_issues"
                ? "warning"
                : "destructive";
          return (
            <Badge variant={variant} className="font-mono text-[10px]">
              {st}
            </Badge>
          );
        },
      },
      {
        accessorKey: "page_count",
        header: "Pages",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">{row.original.page_count}</span>
        ),
      },
      {
        accessorKey: "chunk_count",
        header: "Chunks",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">{row.original.chunk_count}</span>
        ),
      },
      {
        accessorKey: "table_chunks",
        header: "Tables",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">{row.original.table_chunks}</span>
        ),
      },
    ],
    [],
  );

  return (
    <div className="space-y-4" data-testid="rag-search-tab">
      <Card className="border-[#E2E8F0] bg-white shadow-none">
        <CardHeader className="pb-2 pt-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#475569]">
              <FileSearch className="size-3.5 text-[#1D4ED8]" />
              <span>Official Disclosure Passage Search (Hybrid BM25 + FAISS RRF)</span>
            </CardTitle>
            {coverageData ? (
              <span className="font-mono text-[11px] text-[#64748B]">
                {coverageData.indexed_sources}/{coverageData.total_manifest_sources} sources indexed ·{" "}
                {coverageData.total_chunks} chunks · {coverageData.inaccessible_sources} inaccessible
              </span>
            ) : null}
          </div>
        </CardHeader>

        <CardContent className="space-y-3 pb-4">
          <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row">
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search qualitative disclosures, MD&A commentary, 5G rollout, tariff revisions, AGR..."
              aria-label="Document search query"
              className="h-10 flex-1 border-[#CBD5E1] bg-[#F8FAFC] text-sm focus-visible:bg-white"
              data-testid="rag-search-input"
            />
            <Button
              type="submit"
              disabled={searchMutation.isPending || query.trim().length < 2}
              className="h-10 bg-[#0F172A] px-5 text-xs font-medium text-white hover:bg-[#1E293B]"
              data-testid="rag-search-submit"
            >
              <Search className="mr-1.5 size-3.5" />
              {searchMutation.isPending ? "Searching..." : "Search Filings"}
            </Button>
          </form>

          {/* Metadata Filters & Retrieval Mode Controls */}
          <div className="flex flex-wrap items-center gap-2 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-2.5 text-xs">
            <span className="flex items-center gap-1 text-[11px] font-medium text-[#475569]">
              <Filter className="size-3" /> Filters:
            </span>

            <Select value={companyFilter} onValueChange={setCompanyFilter}>
              <SelectTrigger size="sm" aria-label="Filter company">
                <SelectValue placeholder="All Entities" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All Entities</SelectItem>
                <SelectItem value="airtel">Bharti Airtel</SelectItem>
                <SelectItem value="jio">Reliance Jio / RIL</SelectItem>
                <SelectItem value="vi">Vodafone Idea</SelectItem>
                <SelectItem value="industry_regulator">TRAI (Regulator)</SelectItem>
              </SelectContent>
            </Select>

            <Select value={periodFilter} onValueChange={setPeriodFilter}>
              <SelectTrigger size="sm" aria-label="Filter period">
                <SelectValue placeholder="All Periods" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All Periods</SelectItem>
                <SelectItem value="2026-Q3">2026-Q3 (Q2 FY27)</SelectItem>
                <SelectItem value="2026-Q2">2026-Q2 (Q1 FY27)</SelectItem>
                <SelectItem value="2026-Q1">2026-Q1 (Q4 FY26)</SelectItem>
                <SelectItem value="2025-Q4">2025-Q4 (Q3 FY26)</SelectItem>
                <SelectItem value="2025-Q3">2025-Q3 (Q2 FY26)</SelectItem>
                <SelectItem value="2025-Q2">2025-Q2 (Q1 FY26)</SelectItem>
              </SelectContent>
            </Select>

            <Select value={docTypeFilter} onValueChange={setDocTypeFilter}>
              <SelectTrigger size="sm" aria-label="Filter document type">
                <SelectValue placeholder="All Document Types" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All Document Types</SelectItem>
                <SelectItem value="investor_presentation">Investor Presentations</SelectItem>
                <SelectItem value="quarterly_report">Quarterly Reports</SelectItem>
                <SelectItem value="media_release">Media / Press Releases</SelectItem>
                <SelectItem value="financial_results">BSE Financial Results</SelectItem>
                <SelectItem value="regulator_report">TRAI QPIR Reports</SelectItem>
                <SelectItem value="regulator_press_release">TRAI Subscription PRs</SelectItem>
              </SelectContent>
            </Select>

            <Select
              value={mode}
              onValueChange={(val) => setMode(val as NonNullable<RagSearchRequest["mode"]>)}
            >
              <SelectTrigger size="sm" aria-label="Retrieval mode">
                <SelectValue placeholder="Mode" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">Auto (Hybrid BM25 + FAISS)</SelectItem>
                <SelectItem value="hybrid">Hybrid (RRF)</SelectItem>
                <SelectItem value="bm25_only">BM25 Only (Lexical)</SelectItem>
                <SelectItem value="vector_only">Vector Only (FAISS)</SelectItem>
              </SelectContent>
            </Select>

            <label className="ml-1 flex cursor-pointer items-center gap-1.5 text-[11px] text-[#334155]">
              <input
                type="checkbox"
                checked={onlyCommentary}
                onChange={(e) => setOnlyCommentary(e.target.checked)}
                className="size-3.5 accent-[#1D4ED8]"
              />
              Commentary Only
            </label>

            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-[#334155]">
              <input
                type="checkbox"
                checked={excludeOcrNoisy}
                onChange={(e) => setExcludeOcrNoisy(e.target.checked)}
                className="size-3.5 accent-[#1D4ED8]"
              />
              Exclude OCR-Noisy
            </label>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {SAMPLE_DOC_QUERIES.map((sq) => (
              <Button
                key={sq}
                type="button"
                variant="outline"
                size="sm"
                className="h-auto px-2.5 py-1 text-[11px] text-[#334155]"
                onClick={() => runSearch(sq)}
              >
                {sq}
              </Button>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Search States */}
      {searchMutation.isPending ? (
        <LoadingBlock title="Searching BM25 & FAISS indexes with strict metadata filters…" rows={4} />
      ) : null}

      {searchMutation.isError ? (
        <StateBanner
          variant="error"
          title="Document search failed"
          message={searchMutation.error.message}
          code={searchMutation.error.code}
        />
      ) : null}

      {lastResult ? (
        lastResult.insufficient_evidence || (lastResult.evidence ?? []).length === 0 ? (
          <StateBanner
            variant="empty"
            title="Insufficient Matching Document Evidence"
            message={
              lastResult.insufficiency_reason ??
              lastResult.filter_conflict_reason ??
              "No official document passages matched your active metadata filters. Filters are never silently broadened."
            }
          />
        ) : (
          <RagEvidencePanel
            evidence={lastResult.evidence ?? []}
            metadata={{
              retrieval_mode: lastResult.retrieval_mode,
              fallback_reason: lastResult.fallback_reason,
              index_version: lastResult.index_version,
              dataset_version: lastResult.dataset_version,
              embedding_model_id: lastResult.embedding_model_id,
              normalized_query: lastResult.normalized_query,
              resolved_filters: lastResult.resolved_filters,
              filter_conflict_reason: lastResult.filter_conflict_reason,
              insufficient_evidence: lastResult.insufficient_evidence,
              insufficiency_reason: lastResult.insufficiency_reason,
              total_candidates_after_filter: lastResult.total_candidates_after_filter,
              duplicates_removed: lastResult.duplicates_removed,
              conflicts: lastResult.conflicts,
              latency_ms: lastResult.latency_ms,
              stage_timings_ms: lastResult.stage_timings_ms,
            }}
            conflicts={lastResult.conflicts ?? []}
          />
        )
      ) : null}

      {/* Document & Chunk Coverage Matrix */}
      <Card className="border-[#E2E8F0] bg-white shadow-none">
        <CardHeader className="pb-2 pt-3">
          <button
            type="button"
            onClick={() => setShowCoverage((prev) => !prev)}
            className="flex w-full items-center justify-between text-left"
          >
            <CardTitle className="text-xs font-semibold uppercase tracking-wider text-[#475569]">
              Indexed Disclosure & Quality Coverage ({(coverageData?.documents ?? []).length} Official Manifest Entries)
            </CardTitle>
            {showCoverage ? (
              <ChevronUp className="size-4 text-[#64748B]" />
            ) : (
              <ChevronDown className="size-4 text-[#64748B]" />
            )}
          </button>
        </CardHeader>
        {showCoverage ? (
          <CardContent className="pb-4">
            {coverageLoading ? (
              <LoadingBlock title="Loading document coverage inventory…" rows={4} />
            ) : coverageData ? (
              <DataTable
                data={coverageData.documents ?? []}
                columns={coverageColumns}
                compact
                maxHeightClassName="max-h-80"
              />
            ) : (
              <StateBanner
                variant="empty"
                title="Document Coverage Unavailable"
                message="Run `quantour build-rag-index` to inspect indexed chunk coverage."
              />
            )}
          </CardContent>
        ) : null}
      </Card>
    </div>
  );
}
