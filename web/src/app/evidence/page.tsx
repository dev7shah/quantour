"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import {
  Check,
  Copy,
  ExternalLink,
  FileCheck2,
  FileSearch,
  FileText,
  Filter,
  Globe,
  HardDriveDownload,
  RotateCcw,
  Search,
  X,
} from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { ObservationAuditCard } from "@/components/evidence/ObservationAuditCard";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  useCompanies,
  useMetrics,
  useObservationDetail,
  useObservationEvidence,
  usePeriods,
  useScopes,
  useSourceDetail,
  useSources,
} from "@/lib/api/queries";
import type {
  ObservationEvidenceModel,
  SourceProvenanceModel,
  ValidationStatus,
} from "@/lib/api/types";
import {
  getCompanyColor,
  getScopeGroupShortLabel,
  SCOPE_GROUP_METADATA,
  VALIDATION_STATUS_STYLES,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import {
  formatChecksum,
  formatDate,
  formatMetricValue,
  formatPeriodShort,
} from "@/lib/format";
import { cn } from "@/lib/utils";

const VALIDATION_FILTER_OPTIONS: { id: "all" | ValidationStatus; label: string }[] = [
  { id: "all", label: "All Statuses" },
  { id: "valid", label: "Valid" },
  { id: "quarantined", label: "Quarantined" },
  { id: "missing", label: "Missing / N/A" },
  { id: "pending", label: "Pending Review" },
];

function formatFileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) {
    return "—";
  }
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function getStatusBadgeVariant(
  status: string,
): "success" | "warning" | "secondary" | "primary" {
  switch (status) {
    case "valid":
      return "success";
    case "quarantined":
      return "warning";
    case "pending":
      return "primary";
    default:
      return "secondary";
  }
}

function SelectedSourceDetailPanel({
  sourceId,
  onClear,
  onFilterObservations,
}: {
  sourceId: string;
  onClear: () => void;
  onFilterObservations: (sourceId: string) => void;
}) {
  const { openEvidence } = useEvidenceDrawer();
  const { data, isLoading, isError, error, refetch } = useSourceDetail(sourceId);
  const [copiedSha, setCopiedSha] = useState(false);

  if (isLoading) {
    return <LoadingBlock title={`Loading manifest detail for ${sourceId}…`} rows={4} />;
  }

  if (isError) {
    return (
      <StateBanner
        variant="error"
        title="Unable to load source detail"
        message={error?.message ?? `Failed to load source '${sourceId}'.`}
        code={error?.code}
        actionLabel="Retry"
        onAction={() => void refetch()}
      />
    );
  }

  if (!data) return null;

  const { source, observation_count, observations = [] } = data;
  const hasDocUrl = Boolean(source.document_url && source.document_url.trim());
  const hasLandingUrl = Boolean(
    source.landing_page_url && source.landing_page_url.trim(),
  );
  const hasSha = Boolean(
    source.sha256_checksum && source.sha256_checksum.trim(),
  );

  const handleCopySha = async () => {
    if (!source.sha256_checksum) return;
    try {
      await navigator.clipboard.writeText(source.sha256_checksum);
      setCopiedSha(true);
      setTimeout(() => setCopiedSha(false), 1800);
    } catch {
      // Ignore clipboard failures.
    }
  };

  return (
    <Card className="border-[#1D4ED8]/40 bg-white">
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-2 bg-blue-50/40">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="primary" className="font-mono text-[10px]">
              {source.source_id}
            </Badge>
            <Badge
              variant={
                source.download_status === "cached" ? "success" : "warning"
              }
              className="text-[10px]"
            >
              {source.download_status}
            </Badge>
            <Badge variant="outline" className="font-mono text-[10px]">
              {source.source_type}
            </Badge>
            <Badge variant="secondary" className="font-mono text-[10px]">
              {observation_count} linked observation
              {observation_count === 1 ? "" : "s"}
            </Badge>
          </div>
          <CardTitle className="text-sm">{source.title}</CardTitle>
          <p className="text-xs text-[#475569]">
            {source.publisher} · {source.entity_name} ·{" "}
            {formatPeriodShort(source.period_id, source.fiscal_period_code)} (
            {source.period_id}) · Published {formatDate(source.publication_date)}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant="default"
            size="xs"
            onClick={() => onFilterObservations(source.source_id)}
          >
            <Filter className="size-3" />
            Filter Observations ({observation_count})
          </Button>
          <Button
            variant="ghost"
            size="xs"
            onClick={onClear}
            aria-label="Close selected source detail"
          >
            <X className="size-3.5" />
          </Button>
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        <dl className="grid grid-cols-1 gap-2 rounded border border-[#E2E8F0] bg-[#F6F8FA] p-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              SHA-256 Checksum
            </dt>
            <dd className="mt-0.5 flex items-center gap-1.5 font-mono text-[11px] text-[#0F172A]">
              {hasSha ? (
                <>
                  <span title={source.sha256_checksum ?? undefined}>
                    {formatChecksum(source.sha256_checksum, 10, 8)}
                  </span>
                  <button
                    type="button"
                    onClick={handleCopySha}
                    aria-label="Copy SHA-256 checksum"
                    className="inline-flex h-5 w-5 items-center justify-center rounded border border-transparent text-[#475569] hover:border-[#CBD5E1] hover:bg-white hover:text-[#0F172A] cursor-pointer"
                  >
                    {copiedSha ? (
                      <Check className="size-3 text-emerald-600" />
                    ) : (
                      <Copy className="size-3" />
                    )}
                  </button>
                </>
              ) : (
                <span className="text-amber-800">Not published / no file</span>
              )}
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              File Size & Pages
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {formatFileSize(source.file_size_bytes)} ·{" "}
              {source.page_count !== null && source.page_count !== undefined
                ? `${source.page_count} pages`
                : "—"}
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Downloaded At
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {formatDate(source.downloaded_at)}
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Official Links
            </dt>
            <dd className="mt-0.5 flex flex-wrap items-center gap-2">
              {hasDocUrl ? (
                <a
                  href={source.document_url!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[#1D4ED8] hover:underline"
                >
                  Official PDF <ExternalLink className="size-3" />
                </a>
              ) : (
                <span className="text-amber-800">PDF not published</span>
              )}
              {hasLandingUrl ? (
                <a
                  href={source.landing_page_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-[#475569] hover:text-[#0F172A] hover:underline"
                >
                  Portal <ExternalLink className="size-3" />
                </a>
              ) : null}
            </dd>
          </div>
        </dl>

        {source.notes ? (
          <p className="rounded border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-xs text-[#475569]">
            <span className="font-semibold text-[#0F172A]">Manifest Note: </span>
            {source.notes}
          </p>
        ) : null}

        {observations.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Linked Observations (click to inspect in Evidence Drawer)
            </div>
            <div className="grid grid-cols-1 gap-1.5 md:grid-cols-2">
              {observations.map((obs) => (
                <button
                  key={obs.observation_id}
                  type="button"
                  onClick={() =>
                    openEvidence({
                      kind: "observation",
                      observationId: obs.observation_id,
                      title: `${obs.company_name} · ${obs.metric_name} (${obs.period_id})`,
                    })
                  }
                  className="flex items-center justify-between gap-2 rounded border border-[#E2E8F0] bg-white px-2.5 py-2 text-left text-xs transition-colors hover:border-[#1D4ED8]/50 hover:bg-slate-50 cursor-pointer"
                >
                  <div className="min-w-0 truncate">
                    <span className="font-semibold text-[#0F172A]">
                      {obs.company_name}
                    </span>{" "}
                    <span className="text-[#475569]">· {obs.metric_name}</span>
                    <span className="ml-1 font-mono text-[10px] text-[#475569]">
                      ({obs.reporting_scope})
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <span className="font-mono text-[11px] font-medium text-[#0F172A]">
                      {obs.canonical_value !== null &&
                      obs.canonical_value !== undefined
                        ? formatMetricValue(
                            obs.canonical_value,
                            obs.canonical_unit,
                          )
                        : "NULL"}
                    </span>
                    <Badge
                      variant={getStatusBadgeVariant(obs.validation_status)}
                      className="text-[10px]"
                    >
                      {obs.validation_status}
                    </Badge>
                  </div>
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

function EvidenceExplorerContent() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { industryId } = useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();

  // Deep-linked URL params
  const activeObservationId = searchParams.get("observation_id") ?? "";
  const sourceIdFilter = searchParams.get("source_id") ?? "all";
  const companyFilter = searchParams.get("company_id") ?? "all";
  const metricFilter = searchParams.get("metric_id") ?? "all";
  const periodFilter = searchParams.get("period_id") ?? "all";
  const statusFilter = searchParams.get("validation_status") ?? "all";
  const scopeFilter = searchParams.get("scope_group") ?? "all";
  const extractionFilter = searchParams.get("extraction_method") ?? "all";
  const activeTab = searchParams.get("tab") === "sources" ? "sources" : "observations";

  // Local search input with debounce synced to ?search=
  const urlSearch = searchParams.get("search") ?? "";
  const [searchDraft, setSearchDraft] = useState<string>(urlSearch);

  useEffect(() => {
    setSearchDraft(urlSearch);
  }, [urlSearch]);

  // Tab 2 manifest filters & selection
  const [manifestStatusFilter, setManifestStatusFilter] = useState<string>("all");
  const [manifestTypeFilter, setManifestTypeFilter] = useState<string>("all");
  const [manifestCompanyFilter, setManifestCompanyFilter] = useState<string>("all");
  const [selectedManifestSourceId, setSelectedManifestSourceId] = useState<string | null>(
    null,
  );

  const updateUrlParams = useCallback(
    (patch: Record<string, string | null | undefined>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (!v || v === "all") {
          next.delete(k);
        } else {
          next.set(k, v);
        }
      }
      const qs = next.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      const trimmed = searchDraft.trim();
      if (trimmed !== urlSearch) {
        updateUrlParams({ search: trimmed || null });
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [searchDraft, urlSearch, updateUrlParams]);

  const handleResetObsFilters = useCallback(() => {
    setSearchDraft("");
    updateUrlParams({
      observation_id: null,
      source_id: null,
      company_id: null,
      metric_id: null,
      period_id: null,
      validation_status: null,
      scope_group: null,
      extraction_method: null,
      search: null,
    });
  }, [updateUrlParams]);

  // Catalog queries
  const { data: companiesData } = useCompanies(industryId);
  const { data: metricsData } = useMetrics(industryId);
  const { data: periodsData } = usePeriods(industryId);
  const { data: scopesData } = useScopes(industryId);

  // Selected observation detail (when deep-linked via ?observation_id=)
  const {
    data: selectedObsDetail,
    isLoading: selectedObsLoading,
    isError: selectedObsError,
    error: selectedObsErrObj,
  } = useObservationDetail(activeObservationId, {
    enabled: Boolean(activeObservationId),
  });

  // Tab 1: Observations audit table
  const {
    data: obsData,
    isLoading: obsLoading,
    isError: obsIsError,
    error: obsError,
    refetch: refetchObs,
  } = useObservationEvidence({
    industry_id: industryId,
    company_id: companyFilter === "all" ? undefined : companyFilter,
    period_id: periodFilter === "all" ? undefined : periodFilter,
    metric_id: metricFilter === "all" ? undefined : metricFilter,
    scope_group: scopeFilter === "all" ? undefined : scopeFilter,
    validation_status:
      statusFilter === "all"
        ? undefined
        : (statusFilter as ValidationStatus),
    source_id: sourceIdFilter === "all" ? undefined : sourceIdFilter,
    extraction_method:
      extractionFilter === "all" ? undefined : extractionFilter,
    search: urlSearch || undefined,
    limit: 500,
    offset: 0,
  });

  // Tab 2: Source document manifest (unfiltered list for dropdown options + filtered for manifest)
  const { data: allSourcesData } = useSources({ industry_id: industryId });
  const {
    data: manifestData,
    isLoading: manifestLoading,
    isError: manifestIsError,
    error: manifestError,
    refetch: refetchManifest,
  } = useSources({
    industry_id: industryId,
    download_status:
      manifestStatusFilter === "all" ? undefined : manifestStatusFilter,
    source_type:
      manifestTypeFilter === "all" ? undefined : manifestTypeFilter,
    company_id:
      manifestCompanyFilter === "all" ? undefined : manifestCompanyFilter,
  });

  const obsItems = useMemo(() => obsData?.items ?? [], [obsData?.items]);
  const allSources = useMemo(
    () => allSourcesData?.items ?? [],
    [allSourcesData?.items],
  );
  const manifestItems = useMemo(
    () => manifestData?.items ?? [],
    [manifestData?.items],
  );

  const extractionMethods = useMemo(() => {
    const set = new Set<string>([
      "pdf_table_manual_verified",
      "pdf_table_python",
      "regulatory_table_verified",
    ]);
    for (const item of obsItems) {
      if (item.extraction_method) set.add(item.extraction_method);
    }
    return Array.from(set).sort();
  }, [obsItems]);

  const sourceTypeOptions = useMemo(() => {
    const set = new Set<string>();
    for (const s of allSources) {
      if (s.source_type) set.add(s.source_type);
    }
    return Array.from(set).sort();
  }, [allSources]);

  const scopeOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const [k, meta] of Object.entries(SCOPE_GROUP_METADATA)) {
      map.set(k, meta.shortLabel);
    }
    for (const g of scopesData?.scope_groups ?? []) {
      if (!map.has(g.scope_group)) {
        map.set(g.scope_group, getScopeGroupShortLabel(g.scope_group));
      }
    }
    return Array.from(map.entries()).map(([id, label]) => ({ id, label }));
  }, [scopesData]);

  const periodOptions = useMemo(
    () =>
      [...(periodsData?.items ?? [])].sort(
        (a, b) => b.period_seq - a.period_seq,
      ),
    [periodsData],
  );

  const manifestStats = useMemo(() => {
    const cached = allSources.filter((s) => s.download_status === "cached").length;
    const notPublished = allSources.filter(
      (s) => s.download_status === "not_published",
    ).length;
    const totalLinkedObs = allSources.reduce(
      (acc, s) => acc + s.total_observations,
      0,
    );
    return {
      total: allSources.length,
      cached,
      notPublished,
      totalLinkedObs,
    };
  }, [allSources]);

  const obsColumns = useMemo<ColumnDef<ObservationEvidenceModel, unknown>[]>(
    () => [
      {
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="flex items-center gap-1.5 whitespace-nowrap">
              <span
                className="inline-block h-2 w-2 shrink-0 rounded-full"
                style={{ backgroundColor: getCompanyColor(r.company_id) }}
              />
              <span className="font-medium text-[#0F172A]">{r.company_name}</span>
            </div>
          );
        },
      },
      {
        accessorKey: "period_id",
        header: "Period",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="whitespace-nowrap font-mono text-[11px]">
              <div className="font-medium text-[#0F172A]">
                {formatPeriodShort(r.period_id, r.fiscal_period_code)}
              </div>
              <div className="text-[10px] text-[#475569]">{r.period_id}</div>
            </div>
          );
        },
      },
      {
        accessorKey: "metric_name",
        header: "Metric",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div>
              <div className="font-medium text-[#0F172A]">{r.metric_name}</div>
              <div className="font-mono text-[10px] text-[#475569]">
                {r.metric_id}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "reporting_scope",
        header: "Reporting Scope",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div>
              <div className="font-mono text-[11px] text-[#0F172A]">
                {r.reporting_scope}
              </div>
              <div className="text-[10px] text-[#475569]">
                {getScopeGroupShortLabel(r.scope_group)}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "canonical_value",
        header: "Canonical Value",
        cell: ({ row }) => {
          const r = row.original;
          const hasVal =
            r.canonical_value !== null && r.canonical_value !== undefined;
          return (
            <div className="whitespace-nowrap text-right font-mono tabular-nums">
              {hasVal ? (
                <div className="font-semibold text-[#0F172A]">
                  {formatMetricValue(r.canonical_value, r.canonical_unit)}
                </div>
              ) : (
                <Badge variant="secondary" className="font-mono text-[10px]">
                  NULL
                </Badge>
              )}
              <div className="text-[10px] text-[#475569]">
                {r.canonical_unit}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "raw_value",
        header: "Original Raw",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="whitespace-nowrap text-right font-mono tabular-nums">
              <div className="text-[11px] text-[#0F172A]">
                {r.raw_value && r.raw_value.trim() ? r.raw_value : "—"}
              </div>
              <div className="text-[10px] text-[#475569]">
                {r.raw_unit ?? "—"}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "transformation_note",
        header: "Transformation",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="max-w-[190px] text-[11px] text-[#475569]">
              <div className="truncate font-mono text-[#0F172A]">
                {r.transformation_note ?? "—"}
              </div>
              {r.transformation_factor !== null &&
              r.transformation_factor !== undefined ? (
                <div className="font-mono text-[10px] text-[#475569]">
                  factor ×{r.transformation_factor}
                </div>
              ) : null}
            </div>
          );
        },
      },
      {
        accessorKey: "validation_status",
        header: "Validation & Review",
        cell: ({ row }) => {
          const r = row.original;
          const meta = VALIDATION_STATUS_STYLES[r.validation_status];
          return (
            <div className="space-y-1 whitespace-nowrap">
              <Badge
                variant={getStatusBadgeVariant(r.validation_status)}
                className="gap-1 text-[10px]"
              >
                <span
                  className={cn(
                    "h-1.5 w-1.5 rounded-full",
                    meta?.dotClass ?? "bg-slate-500",
                  )}
                />
                {meta?.label ?? r.validation_status}
              </Badge>
              <div className="font-mono text-[10px] text-[#475569]">
                {r.null_reason_type ?? r.review_status}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "source_id",
        header: "Source & Page",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="whitespace-nowrap font-mono text-[11px]">
              <div className="text-[#1D4ED8]">{r.source_id}</div>
              <div className="text-[10px] text-[#475569]">
                {r.source_page_number !== null &&
                r.source_page_number !== undefined
                  ? `p. ${r.source_page_number}`
                  : "Page —"}
              </div>
            </div>
          );
        },
      },
    ],
    [],
  );

  const sourceColumns = useMemo<ColumnDef<SourceProvenanceModel, unknown>[]>(
    () => [
      {
        accessorKey: "source_id",
        header: "Source ID",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] font-medium text-[#1D4ED8]">
            {row.original.source_id}
          </span>
        ),
      },
      {
        accessorKey: "entity_name",
        header: "Entity",
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-medium text-[#0F172A]">
            {row.original.entity_name}
          </span>
        ),
      },
      {
        accessorKey: "period_id",
        header: "Period",
        cell: ({ row }) => (
          <div className="whitespace-nowrap font-mono text-[11px]">
            <div className="text-[#0F172A]">
              {formatPeriodShort(
                row.original.period_id,
                row.original.fiscal_period_code,
              )}
            </div>
            <div className="text-[10px] text-[#475569]">
              {row.original.period_id}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "source_type",
        header: "Type",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-[10px]">
            {row.original.source_type}
          </Badge>
        ),
      },
      {
        accessorKey: "title",
        header: "Document Title",
        cell: ({ row }) => (
          <div className="max-w-[260px]">
            <div className="truncate font-medium text-[#0F172A]" title={row.original.title}>
              {row.original.title}
            </div>
            <div className="truncate text-[10px] text-[#475569]">
              {row.original.publisher}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "publication_date",
        header: "Published",
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-mono text-[11px] text-[#475569]">
            {formatDate(row.original.publication_date)}
          </span>
        ),
      },
      {
        accessorKey: "download_status",
        header: "Status",
        cell: ({ row }) => {
          const st = row.original.download_status;
          return (
            <Badge
              variant={
                st === "cached"
                  ? "success"
                  : st === "not_published"
                    ? "warning"
                    : "secondary"
              }
              className="text-[10px]"
            >
              {st}
            </Badge>
          );
        },
      },
      {
        accessorKey: "page_count",
        header: "Pages",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] tabular-nums text-[#0F172A]">
            {row.original.page_count ?? "—"}
          </span>
        ),
      },
      {
        accessorKey: "sha256_checksum",
        header: "SHA-256",
        cell: ({ row }) => (
          <code
            className="font-mono text-[11px] text-[#475569]"
            title={row.original.sha256_checksum ?? undefined}
          >
            {formatChecksum(row.original.sha256_checksum, 8, 4)}
          </code>
        ),
      },
      {
        accessorKey: "total_observations",
        header: "Obs (V / Q / M)",
        cell: ({ row }) => {
          const s = row.original;
          return (
            <div className="flex items-center gap-1 whitespace-nowrap font-mono text-[10px]">
              <Badge variant="success" className="px-1 py-0 text-[10px]">
                {s.valid_count}
              </Badge>
              <Badge variant="warning" className="px-1 py-0 text-[10px]">
                {s.quarantined_count}
              </Badge>
              <Badge variant="secondary" className="px-1 py-0 text-[10px]">
                {s.missing_count}
              </Badge>
            </div>
          );
        },
      },
      {
        id: "official_links",
        header: "Official Links",
        cell: ({ row }) => {
          const s = row.original;
          const hasDoc = Boolean(s.document_url && s.document_url.trim());
          const hasLanding = Boolean(
            s.landing_page_url && s.landing_page_url.trim(),
          );
          return (
            <div
              className="flex items-center gap-1.5 whitespace-nowrap"
              onClick={(e) => e.stopPropagation()}
            >
              {hasDoc ? (
                <a
                  href={s.document_url!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 text-[11px] font-medium text-[#1D4ED8] hover:border-[#1D4ED8]"
                >
                  <FileText className="size-3" />
                  PDF
                </a>
              ) : (
                <span className="text-[10px] text-amber-800">Unpublished</span>
              )}
              {hasLanding ? (
                <a
                  href={s.landing_page_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 text-[11px] text-[#475569] hover:text-[#0F172A]"
                >
                  <Globe className="size-3" />
                  Portal
                </a>
              ) : null}
            </div>
          );
        },
      },
    ],
    [],
  );

  const hasObsFilters =
    sourceIdFilter !== "all" ||
    companyFilter !== "all" ||
    metricFilter !== "all" ||
    periodFilter !== "all" ||
    statusFilter !== "all" ||
    scopeFilter !== "all" ||
    extractionFilter !== "all" ||
    Boolean(urlSearch);

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Evidence Explorer
            </h1>
            <Badge variant="primary" className="gap-1 font-mono text-[10px]">
              <FileCheck2 className="size-3" />
              Full Raw-to-Canonical Provenance
            </Badge>
          </div>
          <p className="text-xs text-[#475569]">
            Inspect audited observation records, unit scaling lineage, verbatim
            PDF snippets, and SHA-256 verified official filing sources.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" className="font-mono text-xs">
            {obsData ? `${obsData.total} Observations` : "…"}
          </Badge>
          <Badge variant="secondary" className="gap-1 font-mono text-xs">
            <HardDriveDownload className="size-3 text-emerald-700" />
            {manifestStats.cached}/{manifestStats.total} Sources Cached
          </Badge>
        </div>
      </div>

      {/* Deep-linked Observation Provenance Panel */}
      {activeObservationId ? (
        <Card className="border-[#1D4ED8]/40 bg-blue-50/20">
          <CardHeader className="flex-row flex-wrap items-center justify-between gap-2 bg-white">
            <div className="flex items-center gap-2">
              <FileSearch className="size-4 text-[#1D4ED8]" />
              <CardTitle>
                Selected Observation Audit ·{" "}
                <span className="font-mono text-xs text-[#1D4ED8]">
                  {activeObservationId}
                </span>
              </CardTitle>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="xs"
                onClick={() =>
                  openEvidence({
                    kind: "observation",
                    observationId: activeObservationId,
                    title: selectedObsDetail
                      ? `${selectedObsDetail.company_name} · ${selectedObsDetail.metric_name}`
                      : undefined,
                  })
                }
              >
                Open in Side Drawer
              </Button>
              <Button
                variant="ghost"
                size="xs"
                onClick={() => updateUrlParams({ observation_id: null })}
              >
                <X className="size-3.5" />
                Clear Selection
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            {selectedObsLoading ? (
              <LoadingBlock
                title={`Fetching audit record ${activeObservationId}…`}
                rows={4}
              />
            ) : selectedObsError ? (
              <StateBanner
                variant="error"
                title="Observation deep link not found"
                message={
                  selectedObsErrObj?.message ??
                  `No record found for '${activeObservationId}'.`
                }
                code={selectedObsErrObj?.code}
                actionLabel="Clear Selection"
                onAction={() => updateUrlParams({ observation_id: null })}
              />
            ) : selectedObsDetail ? (
              <ObservationAuditCard
                observation={selectedObsDetail}
                showExplorerLink={false}
              />
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <Tabs
        value={activeTab}
        onValueChange={(val) =>
          updateUrlParams({ tab: val === "sources" ? "sources" : null })
        }
      >
        <TabsList>
          <TabsTrigger value="observations">
            Observations Audit ({obsData?.total ?? "…"})
          </TabsTrigger>
          <TabsTrigger value="sources">
            Source Document Manifest ({manifestStats.total || "…"})
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: Observations Audit */}
        <TabsContent value="observations" className="space-y-4">
          <Card className="border-[#E2E8F0] bg-white">
            <CardContent className="space-y-3 p-3.5">
              {/* Row 1: Search + primary filters */}
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                <div className="space-y-1 sm:col-span-2">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Full-Text Search (Snippets, Source Titles, IDs, Reasons)
                  </label>
                  <div className="relative">
                    <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#475569]" />
                    <Input
                      value={searchDraft}
                      onChange={(e) => setSearchDraft(e.target.value)}
                      placeholder="Search snippets, raw values, source_id, review reasons…"
                      className="pl-8"
                      aria-label="Search observation evidence"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Validation Status
                  </label>
                  <Select
                    value={statusFilter}
                    onValueChange={(v) =>
                      updateUrlParams({ validation_status: v })
                    }
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {VALIDATION_FILTER_OPTIONS.map((opt) => (
                        <SelectItem key={opt.id} value={opt.id}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Company
                  </label>
                  <Select
                    value={companyFilter}
                    onValueChange={(v) => updateUrlParams({ company_id: v })}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Companies</SelectItem>
                      {(companiesData?.items ?? []).map((c) => (
                        <SelectItem key={c.company_id} value={c.company_id}>
                          {c.company_name} ({c.company_id})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>

              {/* Row 2: Metric, Period, Scope Group, Extraction Method, Source ID */}
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Metric
                  </label>
                  <Select
                    value={metricFilter}
                    onValueChange={(v) => updateUrlParams({ metric_id: v })}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Metrics</SelectItem>
                      {(metricsData?.items ?? []).map((m) => (
                        <SelectItem key={m.metric_id} value={m.metric_id}>
                          {m.metric_name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Reporting Period
                  </label>
                  <Select
                    value={periodFilter}
                    onValueChange={(v) => updateUrlParams({ period_id: v })}
                  >
                    <SelectTrigger className="w-full font-mono">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Periods</SelectItem>
                      {periodOptions.map((p) => (
                        <SelectItem key={p.period_id} value={p.period_id}>
                          {formatPeriodShort(p.period_id, p.fiscal_period_code)} ·{" "}
                          {p.period_id}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Scope Group
                  </label>
                  <Select
                    value={scopeFilter}
                    onValueChange={(v) => updateUrlParams({ scope_group: v })}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Scope Groups</SelectItem>
                      {scopeOptions.map((opt) => (
                        <SelectItem key={opt.id} value={opt.id}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Extraction Method
                  </label>
                  <Select
                    value={extractionFilter}
                    onValueChange={(v) =>
                      updateUrlParams({ extraction_method: v })
                    }
                  >
                    <SelectTrigger className="w-full font-mono">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Methods</SelectItem>
                      {extractionMethods.map((method) => (
                        <SelectItem key={method} value={method}>
                          {method}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                    Source Document ID
                  </label>
                  <Select
                    value={sourceIdFilter}
                    onValueChange={(v) => updateUrlParams({ source_id: v })}
                  >
                    <SelectTrigger className="w-full font-mono">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All 28 Sources</SelectItem>
                      {allSources.map((s) => (
                        <SelectItem key={s.source_id} value={s.source_id}>
                          {s.source_id}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2 text-[11px] text-[#475569]">
                <span>
                  Click any observation row to inspect full provenance, raw vs.
                  canonical lineage, SHA-256 verification, and verbatim snippet.
                </span>
                <div className="flex items-center gap-2">
                  {sourceIdFilter !== "all" ? (
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={() => {
                        setSelectedManifestSourceId(sourceIdFilter);
                        updateUrlParams({ tab: "sources" });
                      }}
                    >
                      <FileText className="size-3 text-[#1D4ED8]" />
                      Inspect Source Manifest ({sourceIdFilter})
                    </Button>
                  ) : null}
                  {hasObsFilters ? (
                    <Button
                      variant="ghost"
                      size="xs"
                      onClick={handleResetObsFilters}
                    >
                      <RotateCcw className="size-3" />
                      Reset Filters
                    </Button>
                  ) : null}
                </div>
              </div>
            </CardContent>
          </Card>

          {obsLoading ? (
            <LoadingBlock title="Querying audited observations…" rows={8} />
          ) : obsIsError ? (
            <StateBanner
              variant="error"
              title="Failed to load observation evidence"
              message={
                obsError?.message ??
                "Could not query /api/v1/evidence/observations."
              }
              code={obsError?.code}
              actionLabel="Retry"
              onAction={() => void refetchObs()}
            />
          ) : (
            <DataTable<ObservationEvidenceModel>
              data={obsItems}
              columns={obsColumns}
              enableSearch={false}
              compact
              pageSize={25}
              emptyMessage="No observations match the selected audit filters."
              onRowClick={(row) => {
                updateUrlParams({ observation_id: row.observation_id });
                openEvidence({
                  kind: "observation",
                  observationId: row.observation_id,
                  title: `${row.company_name} · ${row.metric_name} (${row.period_id})`,
                });
              }}
            />
          )}
        </TabsContent>

        {/* TAB 2: Source Document Manifest */}
        <TabsContent value="sources" className="space-y-4">
          {/* Manifest KPI Strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Card className="border-[#E2E8F0] bg-white">
              <CardContent className="p-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Official Sources
                </div>
                <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-[#0F172A]">
                  {manifestStats.total}
                </div>
              </CardContent>
            </Card>
            <Card className="border-[#E2E8F0] bg-white">
              <CardContent className="p-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Cached Locally (SHA-256)
                </div>
                <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-emerald-700">
                  {manifestStats.cached}
                </div>
              </CardContent>
            </Card>
            <Card className="border-[#E2E8F0] bg-white">
              <CardContent className="p-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Not Yet Published
                </div>
                <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-amber-700">
                  {manifestStats.notPublished}
                </div>
                <div className="text-[10px] text-[#475569]">
                  e.g., pending TRAI QPIR
                </div>
              </CardContent>
            </Card>
            <Card className="border-[#E2E8F0] bg-white">
              <CardContent className="p-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Linked Observations
                </div>
                <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-[#0F172A]">
                  {manifestStats.totalLinkedObs}
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Manifest Filters */}
          <Card className="border-[#E2E8F0] bg-white">
            <CardContent className="flex flex-wrap items-end gap-3 p-3.5">
              <div className="min-w-[160px] flex-1 space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Download Status
                </label>
                <Select
                  value={manifestStatusFilter}
                  onValueChange={setManifestStatusFilter}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All Download Statuses</SelectItem>
                    <SelectItem value="cached">Cached (Verified)</SelectItem>
                    <SelectItem value="not_published">Not Published</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="min-w-[180px] flex-1 space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Source Type
                </label>
                <Select
                  value={manifestTypeFilter}
                  onValueChange={setManifestTypeFilter}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All Source Types</SelectItem>
                    {sourceTypeOptions.map((st) => (
                      <SelectItem key={st} value={st}>
                        {st}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="min-w-[180px] flex-1 space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Entity / Operator
                </label>
                <Select
                  value={manifestCompanyFilter}
                  onValueChange={setManifestCompanyFilter}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All Companies & Regulator</SelectItem>
                    {(companiesData?.items ?? []).map((c) => (
                      <SelectItem key={c.company_id} value={c.company_id}>
                        {c.company_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {manifestStatusFilter !== "all" ||
              manifestTypeFilter !== "all" ||
              manifestCompanyFilter !== "all" ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setManifestStatusFilter("all");
                    setManifestTypeFilter("all");
                    setManifestCompanyFilter("all");
                  }}
                >
                  <RotateCcw className="size-3" />
                  Reset
                </Button>
              ) : null}
            </CardContent>
          </Card>

          {selectedManifestSourceId ? (
            <SelectedSourceDetailPanel
              sourceId={selectedManifestSourceId}
              onClear={() => setSelectedManifestSourceId(null)}
              onFilterObservations={(sid) => {
                updateUrlParams({
                  tab: null,
                  source_id: sid,
                  observation_id: null,
                });
              }}
            />
          ) : null}

          {manifestLoading ? (
            <LoadingBlock title="Loading primary source manifest…" rows={8} />
          ) : manifestIsError ? (
            <StateBanner
              variant="error"
              title="Failed to load Source Document Manifest"
              message={
                manifestError?.message ??
                "Could not query /api/v1/evidence/sources."
              }
              code={manifestError?.code}
              actionLabel="Retry"
              onAction={() => void refetchManifest()}
            />
          ) : (
            <DataTable<SourceProvenanceModel>
              data={manifestItems}
              columns={sourceColumns}
              enableSearch
              searchColumn="title"
              searchPlaceholder="Filter manifest by document title…"
              compact
              pageSize={30}
              emptyMessage="No source documents match the selected filters."
              onRowClick={(row) => setSelectedManifestSourceId(row.source_id)}
            />
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function EvidencePage() {
  return (
    <Suspense
      fallback={
        <LoadingBlock title="Initializing Evidence Explorer…" rows={6} />
      }
    >
      <EvidenceExplorerContent />
    </Suspense>
  );
}
