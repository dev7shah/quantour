"use client";

import { useMemo, useState } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  GitCompareArrows,
  Info,
  Layers,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { CoverageHeatmapChart } from "@/components/charts/CoverageHeatmapChart";
import { KpiCard } from "@/components/common/KpiCard";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { DataTable } from "@/components/data/DataTable";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useQualityOverview } from "@/lib/api/queries";
import type {
  ComparableSeriesItem,
  CoverageCellModel,
  LimitationItem,
  ObservationEvidenceModel,
  ValidationIssueModel,
} from "@/lib/api/types";
import {
  getCompanyColor,
  getCompanyName,
  getScopeGroupShortLabel,
  SEVERITY_STYLES,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { formatMetricValue, formatPeriodShort } from "@/lib/format";
import { cn } from "@/lib/utils";

const VALUE_STATE_META: Record<
  string,
  {
    label: string;
    description: string;
    barClass: string;
    badgeVariant: "success" | "primary" | "destructive" | "secondary" | "warning";
  }
> = {
  non_zero_present: {
    label: "Non-Zero Present",
    description: "Validated or quarantined non-null numerical values (≠ 0)",
    barClass: "bg-emerald-600",
    badgeVariant: "success",
  },
  explicit_zero: {
    label: "Explicit Zero",
    description: "True zero reported in filing (never conflated with NULL)",
    barClass: "bg-[#1D4ED8]",
    badgeVariant: "primary",
  },
  unknown_not_disclosed: {
    label: "Unknown / Not Disclosed",
    description: "Company/filing did not disclose this period item (SQL NULL)",
    barClass: "bg-rose-600",
    badgeVariant: "destructive",
  },
  not_applicable: {
    label: "Structurally Not Applicable",
    description: "Metric does not exist for perimeter (e.g., global multi-currency ARPU)",
    barClass: "bg-slate-500",
    badgeVariant: "secondary",
  },
  unclassified_null: {
    label: "Unclassified NULL",
    description: "Null observation lacking semantic null_reason_type",
    barClass: "bg-amber-600",
    badgeVariant: "warning",
  },
};

const PROVENANCE_FIELD_LABELS: Record<string, string> = {
  has_source_id: "Canonical Source ID Linked",
  has_valid_page_number: "Valid 1-Indexed PDF Page Number",
  has_raw_value: "Original Raw Filing Value Recorded",
  has_evidence_snippet: "Verbatim Filing Snippet Captured",
  has_source_url: "Verified Official HTTPS Document URL",
  has_sha256_checksum: "Verified 64-Char SHA-256 Checksum",
};

function getSeverityBadgeVariant(
  severity: "INFO" | "WARNING" | "ERROR",
): "destructive" | "warning" | "secondary" {
  if (severity === "ERROR") return "destructive";
  if (severity === "WARNING") return "warning";
  return "secondary";
}

function formatIssueDetails(details: ValidationIssueModel["details"]): string {
  if (!details) return "—";
  const entries = Object.entries(details);
  if (entries.length === 0) return "—";
  return entries
    .slice(0, 3)
    .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(" · ");
}

export default function IntegrityPage() {
  const { industryId } = useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();

  const [onlyGaps, setOnlyGaps] = useState(false);
  const [missingFilter, setMissingFilter] = useState<
    "all" | "unknown_not_disclosed" | "not_applicable"
  >("all");
  const [issueSeverityFilter, setIssueSeverityFilter] = useState<string>("ALL");
  const [issueCategoryFilter, setIssueCategoryFilter] = useState<string>("ALL");
  const [issueRuleFilter, setIssueRuleFilter] = useState<string>("ALL");
  const [scopeFilter, setScopeFilter] = useState<
    "all" | "comparable" | "isolated"
  >("all");

  const { data, isLoading, isError, error, refetch } = useQualityOverview({
    industry_id: industryId,
    only_gaps: onlyGaps,
  });

  const counts = data?.counts;
  const quarantinedRecords = useMemo(
    () => data?.quarantined_records ?? [],
    [data?.quarantined_records],
  );
  const missingRecords = useMemo(
    () => data?.missing_records ?? [],
    [data?.missing_records],
  );
  const validationIssues = useMemo(
    () => data?.validation_issues ?? [],
    [data?.validation_issues],
  );
  const comparableScopes = useMemo(
    () => data?.comparable_scopes ?? [],
    [data?.comparable_scopes],
  );
  const unresolvedLimitations = useMemo(
    () => data?.unresolved_limitations ?? [],
    [data?.unresolved_limitations],
  );
  const coverageMatrix = useMemo(
    () => data?.coverage_matrix ?? [],
    [data?.coverage_matrix],
  );

  const unknownMissingCount = useMemo(
    () =>
      missingRecords.filter((r) => r.null_reason_type === "unknown_not_disclosed")
        .length,
    [missingRecords],
  );
  const naMissingCount = useMemo(
    () =>
      missingRecords.filter((r) => r.null_reason_type === "not_applicable")
        .length,
    [missingRecords],
  );

  const filteredMissingRecords = useMemo(() => {
    if (missingFilter === "all") return missingRecords;
    return missingRecords.filter((r) => r.null_reason_type === missingFilter);
  }, [missingRecords, missingFilter]);

  const issueCategoryOptions = useMemo(
    () => Array.from(new Set(validationIssues.map((i) => i.category))).sort(),
    [validationIssues],
  );
  const issueRuleOptions = useMemo(
    () => Array.from(new Set(validationIssues.map((i) => i.rule_id))).sort(),
    [validationIssues],
  );

  const filteredIssues = useMemo(() => {
    return validationIssues.filter((issue) => {
      if (
        issueSeverityFilter !== "ALL" &&
        issue.severity !== issueSeverityFilter
      ) {
        return false;
      }
      if (
        issueCategoryFilter !== "ALL" &&
        issue.category !== issueCategoryFilter
      ) {
        return false;
      }
      if (issueRuleFilter !== "ALL" && issue.rule_id !== issueRuleFilter) {
        return false;
      }
      return true;
    });
  }, [
    validationIssues,
    issueSeverityFilter,
    issueCategoryFilter,
    issueRuleFilter,
  ]);

  const peerComparableCount = useMemo(
    () => comparableScopes.filter((s) => s.is_peer_comparable).length,
    [comparableScopes],
  );
  const isolatedScopeCount = comparableScopes.length - peerComparableCount;

  const filteredComparableScopes = useMemo(() => {
    if (scopeFilter === "comparable") {
      return comparableScopes.filter((s) => s.is_peer_comparable);
    }
    if (scopeFilter === "isolated") {
      return comparableScopes.filter((s) => !s.is_peer_comparable);
    }
    return comparableScopes;
  }, [comparableScopes, scopeFilter]);

  const handleHeatmapCellClick = (cell: CoverageCellModel) => {
    openEvidence({
      kind: "slice",
      title: `${cell.company_name} · ${cell.metric_name} (${formatPeriodShort(cell.period_id, cell.fiscal_period_code)})`,
      companyId: cell.company_id,
      periodId: cell.period_id,
      metricId: cell.metric_id,
      reportingScope: cell.reporting_scope,
      scopeGroup: cell.scope_group,
      methodology: `Cell coverage status is '${cell.coverage_status}' across ${cell.observation_count} observation row(s): ${cell.valid_count} valid, ${cell.quarantined_count} quarantined, ${cell.missing_unknown_count} unknown/not disclosed, ${cell.missing_na_count} structurally N/A.`,
      limitations: cell.review_reasons ? [cell.review_reasons] : undefined,
    });
  };

  // Table Columns
  const quarantinedColumns = useMemo<
    ColumnDef<ObservationEvidenceModel, unknown>[]
  >(
    () => [
      {
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => (
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <span
              className="inline-block h-2 w-2 rounded-full"
              style={{
                backgroundColor: getCompanyColor(row.original.company_id),
              }}
            />
            <span className="font-medium text-[#0F172A]">
              {row.original.company_name}
            </span>
          </div>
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
        accessorKey: "metric_name",
        header: "Metric & Scope",
        cell: ({ row }) => (
          <div>
            <div className="font-medium text-[#0F172A]">
              {row.original.metric_name}
            </div>
            <div className="font-mono text-[10px] text-[#475569]">
              {row.original.reporting_scope} ·{" "}
              {getScopeGroupShortLabel(row.original.scope_group)}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "canonical_value",
        header: "Quarantined Value",
        cell: ({ row }) => {
          const r = row.original;
          return (
            <div className="whitespace-nowrap text-right font-mono tabular-nums">
              <div className="font-semibold text-[#0F172A]">
                {r.canonical_value !== null && r.canonical_value !== undefined
                  ? formatMetricValue(r.canonical_value, r.canonical_unit)
                  : "NULL"}
              </div>
              <div className="text-[10px] text-[#475569]">
                Raw: {r.raw_value ?? "—"} {r.raw_unit ?? ""}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "review_status",
        header: "Review Status",
        cell: ({ row }) => {
          const st = row.original.review_status;
          return (
            <Badge
              variant={st === "needs_review" ? "warning" : "secondary"}
              className="font-mono text-[10px]"
            >
              {st}
            </Badge>
          );
        },
      },
      {
        accessorKey: "review_reason",
        header: "Quarantine Reason",
        cell: ({ row }) => (
          <div className="max-w-[320px] text-xs leading-snug text-[#0F172A]">
            {row.original.review_reason ?? "—"}
          </div>
        ),
      },
      {
        accessorKey: "source_id",
        header: "Source",
        cell: ({ row }) => (
          <div className="whitespace-nowrap font-mono text-[11px] text-[#1D4ED8]">
            {row.original.source_id}
            {row.original.source_page_number
              ? ` · p.${row.original.source_page_number}`
              : ""}
          </div>
        ),
      },
    ],
    [],
  );

  const missingColumns = useMemo<
    ColumnDef<ObservationEvidenceModel, unknown>[]
  >(
    () => [
      {
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => (
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <span
              className="inline-block h-2 w-2 rounded-full"
              style={{
                backgroundColor: getCompanyColor(row.original.company_id),
              }}
            />
            <span className="font-medium text-[#0F172A]">
              {row.original.company_name}
            </span>
          </div>
        ),
      },
      {
        accessorKey: "period_id",
        header: "Period",
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-mono text-[11px] text-[#0F172A]">
            {formatPeriodShort(
              row.original.period_id,
              row.original.fiscal_period_code,
            )}{" "}
            ({row.original.period_id})
          </span>
        ),
      },
      {
        accessorKey: "metric_name",
        header: "Metric & Scope",
        cell: ({ row }) => (
          <div>
            <div className="font-medium text-[#0F172A]">
              {row.original.metric_name}
            </div>
            <div className="font-mono text-[10px] text-[#475569]">
              {row.original.reporting_scope}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "null_reason_type",
        header: "Null Classification",
        cell: ({ row }) => {
          const reason = row.original.null_reason_type;
          const isUnknown = reason === "unknown_not_disclosed";
          return (
            <Badge
              variant={isUnknown ? "destructive" : "secondary"}
              className="font-mono text-[10px]"
            >
              {reason ?? "unclassified"}
            </Badge>
          );
        },
      },
      {
        accessorKey: "review_reason",
        header: "Audit Explanation",
        cell: ({ row }) => (
          <div className="max-w-[340px] text-xs leading-snug text-[#475569]">
            {row.original.review_reason ??
              row.original.evidence_snippet ??
              "Preserved as explicit SQL NULL."}
          </div>
        ),
      },
      {
        accessorKey: "source_id",
        header: "Source",
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-mono text-[11px] text-[#1D4ED8]">
            {row.original.source_id}
            {row.original.source_page_number
              ? ` · p.${row.original.source_page_number}`
              : ""}
          </span>
        ),
      },
    ],
    [],
  );

  const issueColumns = useMemo<ColumnDef<ValidationIssueModel, unknown>[]>(
    () => [
      {
        accessorKey: "issue_seq",
        header: "#",
        cell: ({ row }) => (
          <span className="font-mono text-[11px] text-[#475569]">
            {row.original.issue_seq}
          </span>
        ),
      },
      {
        accessorKey: "severity",
        header: "Severity",
        cell: ({ row }) => {
          const sev = row.original.severity;
          const st = SEVERITY_STYLES[sev];
          return (
            <Badge
              variant={getSeverityBadgeVariant(sev)}
              className="gap-1 text-[10px]"
            >
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  st?.dotClass ?? "bg-slate-500",
                )}
              />
              {sev}
            </Badge>
          );
        },
      },
      {
        accessorKey: "rule_id",
        header: "Rule ID",
        cell: ({ row }) => (
          <code className="font-mono text-[11px] font-medium text-[#0F172A]">
            {row.original.rule_id}
          </code>
        ),
      },
      {
        accessorKey: "category",
        header: "Category",
        cell: ({ row }) => (
          <Badge variant="outline" className="font-mono text-[10px]">
            {row.original.category}
          </Badge>
        ),
      },
      {
        accessorKey: "entity_ref",
        header: "Entity Ref",
        cell: ({ row }) => (
          <code className="font-mono text-[11px] text-[#1D4ED8]">
            {row.original.entity_ref}
          </code>
        ),
      },
      {
        accessorKey: "message",
        header: "Validation Finding",
        cell: ({ row }) => (
          <div className="max-w-[360px] text-xs leading-snug text-[#0F172A]">
            {row.original.message}
          </div>
        ),
      },
      {
        id: "details",
        header: "Structured Details",
        cell: ({ row }) => (
          <code className="block max-w-[220px] truncate font-mono text-[10px] text-[#475569]">
            {formatIssueDetails(row.original.details)}
          </code>
        ),
      },
    ],
    [],
  );

  const scopeColumns = useMemo<ColumnDef<ComparableSeriesItem, unknown>[]>(
    () => [
      {
        accessorKey: "scope_group",
        header: "Scope Group",
        cell: ({ row }) => (
          <div>
            <div className="font-medium text-[#0F172A]">
              {getScopeGroupShortLabel(row.original.scope_group)}
            </div>
            <div className="font-mono text-[10px] text-[#475569]">
              {row.original.scope_group}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "reporting_scope",
        header: "Reporting Scope",
        cell: ({ row }) => (
          <code className="font-mono text-[11px] text-[#0F172A]">
            {row.original.reporting_scope}
          </code>
        ),
      },
      {
        accessorKey: "company_name",
        header: "Company",
        cell: ({ row }) => (
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <span
              className="inline-block h-2 w-2 rounded-full"
              style={{
                backgroundColor: getCompanyColor(row.original.company_id),
              }}
            />
            <span className="font-medium text-[#0F172A]">
              {row.original.company_name}
            </span>
          </div>
        ),
      },
      {
        accessorKey: "metric_name",
        header: "Metric",
        cell: ({ row }) => (
          <div>
            <div className="text-[#0F172A]">{row.original.metric_name}</div>
            <div className="font-mono text-[10px] text-[#475569]">
              {row.original.canonical_unit} · {row.original.aggregation_method}
            </div>
          </div>
        ),
      },
      {
        accessorKey: "valid_periods_count",
        header: "Valid Span",
        cell: ({ row }) => {
          const s = row.original;
          return (
            <div className="whitespace-nowrap font-mono text-[11px]">
              <div className="font-medium text-[#0F172A]">
                {s.valid_periods_count} quarters
              </div>
              <div className="text-[10px] text-[#475569]">
                {s.min_period_id}..{s.max_period_id}
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: "peer_group_company_count",
        header: "Peers",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#0F172A]">
            {row.original.peer_group_company_count}
          </span>
        ),
      },
      {
        accessorKey: "is_peer_comparable",
        header: "Comparability Gate",
        cell: ({ row }) =>
          row.original.is_peer_comparable ? (
            <Badge variant="success" className="text-[10px]">
              Peer-Comparable (≥2 peers)
            </Badge>
          ) : (
            <Badge variant="warning" className="text-[10px]">
              Isolated Single-Company
            </Badge>
          ),
      },
    ],
    [],
  );

  if (isLoading) {
    return (
      <div className="space-y-5">
        <LoadingBlock title="Profiling DuckDB data quality & governance…" rows={6} />
        <LoadingBlock title="Building coverage heatmap & audit registers…" rows={6} />
      </div>
    );
  }

  if (isError || !data || !counts) {
    return (
      <StateBanner
        variant="error"
        title="Unable to load Data Integrity Centre"
        message={
          error?.message ??
          "Could not fetch /api/v1/quality/overview from Quantour API."
        }
        code={error?.code}
        actionLabel="Retry"
        onAction={() => void refetch()}
      />
    );
  }

  const supersededDelta = Math.max(
    counts.quarantined_count - counts.coverage_quarantined_count,
    0,
  );

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Data Integrity Centre
            </h1>
            <Badge variant="primary" className="gap-1 font-mono text-[10px]">
              <ShieldCheck className="size-3" />
              Audit & Governance Console
            </Badge>
          </div>
          <p className="text-xs text-[#475569]">
            Observation-level audit counts, cell-level coverage matrix (
            <code className="font-mono">v_data_coverage_gaps</code>), quarantine
            governance, scope comparability boundaries, and explicit missingness.
          </p>
        </div>

        <Badge variant="secondary" className="font-mono text-xs">
          {counts.source_provenance_count} Primary Sources Verified
        </Badge>
      </div>

      {/* Top KPI Strip (8 Governance Counters) */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <KpiCard
          label="Total Observations"
          value={String(counts.total_observations)}
          subtext={`Across ${counts.coverage_cells_total} coverage matrix cells`}
          badge="observations"
          badgeVariant="secondary"
          methodology="Total rows persisted in DuckDB observations table including valid, quarantined, and explicitly preserved NULL disclosures."
        />
        <KpiCard
          label="Valid Observations"
          value={String(counts.valid_count)}
          subtext={`${counts.coverage_valid_count} active valid cells`}
          badge="Active Analytics"
          badgeVariant="success"
          methodology="Observations passing schema, unit, sanity, and provenance checks (`v_valid_observations`)."
        />
        <KpiCard
          label="Quarantined Records"
          value={String(counts.quarantined_count)}
          subtext={`${counts.coverage_quarantined_count} quarantined-only cells`}
          badge="Excluded from Math"
          badgeVariant="warning"
          methodology="Records preserved in audit log (`observations`) but excluded from active rankings/HHI/analytics due to structural break, provisional status, or restatement supersession."
          onInspectEvidence={() =>
            openEvidence({
              kind: "slice",
              title: "Quarantined Observation Records",
              methodology:
                "All rows with validation_status='quarantined' (structural breaks, provisional TRAI releases, or superseded restatements).",
            })
          }
        />
        <KpiCard
          label="Explicit Missing (NULL)"
          value={String(counts.missing_count)}
          subtext={`${unknownMissingCount} unknown + ${naMissingCount} N/A`}
          badge="Never Zero-Filled"
          badgeVariant="outline"
          methodology="Missing or structurally N/A disclosures stored explicitly as SQL NULL with `null_reason_type`."
        />
        <KpiCard
          label="Needs Review"
          value={String(counts.needs_review_count)}
          subtext="Flagged for analyst sign-off"
          badge={counts.needs_review_count > 0 ? "Pending" : "Clear"}
          badgeVariant={counts.needs_review_count > 0 ? "warning" : "success"}
        />
        <KpiCard
          label="Validation Errors"
          value={String(counts.validation_errors)}
          subtext="Hard rule failures (ERROR)"
          badge={counts.validation_errors === 0 ? "0 Errors" : "Action Needed"}
          badgeVariant={counts.validation_errors === 0 ? "success" : "destructive"}
        />
        <KpiCard
          label="Validation Warnings"
          value={String(counts.validation_warnings)}
          subtext="Non-fatal structural/provisional flags"
          badge="WARNING"
          badgeVariant="warning"
        />
        <KpiCard
          label="Info Notices"
          value={String(counts.validation_info)}
          subtext="Audit trail & restatement notices"
          badge="INFO"
          badgeVariant="secondary"
        />
      </div>

      {/* Observation-Level vs. Cell-Level Reconciliation Callout */}
      <Card className="border-amber-200 bg-amber-50/40">
        <CardContent className="flex items-start gap-3 p-4 text-xs">
          <GitCompareArrows className="mt-0.5 size-4 shrink-0 text-amber-800" />
          <div className="space-y-1.5 leading-relaxed text-[#0F172A]">
            <div className="font-semibold text-amber-950">
              Audit Reconciliation: Observation Rows ({counts.total_observations}) vs. Matrix Coverage Cells ({counts.coverage_cells_total})
            </div>
            <p className="text-[#0F172A]">
              <strong>Why {counts.quarantined_count} quarantined observation rows reconcile to {counts.coverage_quarantined_count} quarantined-only cells:</strong>{" "}
              The <code className="font-mono">observations</code> table preserves every filing version (including{" "}
              <span className="font-mono font-semibold">{supersededDelta}</span>{" "}
              superseded Vodafone Idea <span className="font-mono">2025-Q4</span> restatement rows that remain quarantined in audit history). Because{" "}
              <code className="font-mono">v_data_coverage_gaps</code> aggregates by unique{" "}
              <code className="font-mono">(company_id, reporting_scope, period_id, metric_id)</code>{" "}
              cell, those {supersededDelta} cells already hold newer{" "}
              <span className="font-mono font-semibold">valid</span> restatement observations and resolve to{" "}
              <span className="font-mono font-semibold">valid</span> at the matrix cell level—leaving{" "}
              <span className="font-mono font-semibold">{counts.coverage_quarantined_count}</span>{" "}
              quarantined-only cells (structural M2M break & provisional TRAI shares).
            </p>
            <div className="flex flex-wrap gap-2 pt-0.5 font-mono text-[11px]">
              <Badge variant="success">
                Cells Valid: {counts.coverage_valid_count}
              </Badge>
              <Badge variant="warning">
                Cells Quarantined-Only: {counts.coverage_quarantined_count}
              </Badge>
              <Badge variant="destructive">
                Cells Unknown / Not Disclosed: {counts.coverage_missing_unknown_count}
              </Badge>
              <Badge variant="secondary">
                Cells Structurally N/A: {counts.coverage_missing_na_count}
              </Badge>
              <Badge variant="outline">
                Unrecorded Gaps: {counts.coverage_unrecorded_gap_count}
              </Badge>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Coverage & Missing-Data Heatmap */}
      <Card className="border-[#E2E8F0] bg-white">
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
          <div className="space-y-0.5">
            <CardTitle>Coverage & Missing-Data Matrix</CardTitle>
            <CardDescription>
              Cell-level status across companies, reporting scopes, periods, and
              metrics (<code className="font-mono">v_data_coverage_gaps</code>).
              Click any cell to inspect underlying observations in the drawer.
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant={onlyGaps ? "default" : "outline"}
              size="sm"
              onClick={() => setOnlyGaps((prev) => !prev)}
              aria-pressed={onlyGaps}
            >
              <Eye className="size-3.5" />
              {onlyGaps ? "Showing Gaps Only" : "Show Gaps Only"}
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <CoverageHeatmapChart
            cells={coverageMatrix}
            title={
              onlyGaps
                ? "Non-Valid Coverage Gaps Only"
                : "Full Observation Coverage Matrix"
            }
            onCellClick={handleHeatmapCellClick}
          />
        </CardContent>
      </Card>

      {/* Value State Breakdown & Provenance Completeness */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Value State Breakdown */}
        <Card className="border-[#E2E8F0] bg-white">
          <CardHeader>
            <CardTitle>Semantic Value State Breakdown</CardTitle>
            <CardDescription>
              Explicitly distinguishes valid non-zero values, true zeros,
              undisclosed items, and structurally N/A perimeters.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {(data.value_state_breakdown ?? []).map((item) => {
              const meta = VALUE_STATE_META[item.value_state] ?? {
                label: item.value_state,
                description: "",
                barClass: "bg-slate-500",
                badgeVariant: "secondary" as const,
              };
              const pct =
                counts.total_observations > 0
                  ? (item.count / counts.total_observations) * 100
                  : 0;
              return (
                <div key={item.value_state} className="space-y-1">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2">
                      <Badge variant={meta.badgeVariant} className="text-[10px]">
                        {meta.label}
                      </Badge>
                      <code className="hidden font-mono text-[10px] text-[#475569] sm:inline">
                        {item.value_state}
                      </code>
                    </div>
                    <div className="font-mono text-xs font-semibold tabular-nums text-[#0F172A]">
                      {item.count}{" "}
                      <span className="font-normal text-[#475569]">
                        ({pct.toFixed(1)}%)
                      </span>
                    </div>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={cn("h-full rounded-full", meta.barClass)}
                      style={{ width: `${Math.min(pct, 100)}%` }}
                    />
                  </div>
                  {meta.description ? (
                    <p className="text-[11px] text-[#475569]">
                      {meta.description}
                    </p>
                  ) : null}
                </div>
              );
            })}
          </CardContent>
        </Card>

        {/* Provenance Completeness Summary */}
        <Card className="border-[#E2E8F0] bg-white">
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <div>
                <CardTitle>Provenance Completeness Summary</CardTitle>
                <CardDescription>
                  Audit coverage across all non-null observations (source ID,
                  page reference, raw value, snippet, official URL, SHA-256).
                </CardDescription>
              </div>
              <Badge variant="success" className="gap-1 font-mono text-[10px]">
                <CheckCircle2 className="size-3" />
                Verified
              </Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {(data.provenance_summary ?? []).map((item) => {
              const label =
                PROVENANCE_FIELD_LABELS[item.provenance_field] ??
                item.provenance_field;
              const isFull = item.completeness_pct >= 99.99;
              return (
                <div key={item.provenance_field} className="space-y-1">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-[#0F172A]">{label}</span>
                    <span className="font-mono text-xs font-semibold tabular-nums text-[#0F172A]">
                      {item.present_count}/{item.total_non_null}{" "}
                      <span
                        className={cn(
                          isFull ? "text-emerald-700" : "text-amber-700",
                        )}
                      >
                        ({item.completeness_pct.toFixed(1)}%)
                      </span>
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={cn(
                        "h-full rounded-full",
                        isFull ? "bg-emerald-600" : "bg-amber-500",
                      )}
                      style={{
                        width: `${Math.min(item.completeness_pct, 100)}%`,
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
      </div>

      {/* Tabbed Audit Registers */}
      <Tabs defaultValue="quarantined">
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="quarantined">
            Quarantined Records ({quarantinedRecords.length})
          </TabsTrigger>
          <TabsTrigger value="missing">
            Explicit Missing & N/A ({missingRecords.length})
          </TabsTrigger>
          <TabsTrigger value="issues">
            Validation Issues ({validationIssues.length})
          </TabsTrigger>
          <TabsTrigger value="scopes">
            Scope Compatibility Matrix ({comparableScopes.length})
          </TabsTrigger>
          <TabsTrigger value="limitations">
            Unresolved Limitations ({unresolvedLimitations.length})
          </TabsTrigger>
        </TabsList>

        {/* Register 1: Quarantined Records */}
        <TabsContent value="quarantined" className="space-y-3">
          <StateBanner
            variant="warning"
            title="Quarantined Observations Policy"
            message="Quarantined records are never silently dropped—they remain auditable here and in Evidence Explorer, while analytical rankings, growth series, and HHI calculations automatically exclude them. Click any row to inspect full provenance."
          />
          <DataTable<ObservationEvidenceModel>
            data={quarantinedRecords}
            columns={quarantinedColumns}
            searchColumn="review_reason"
            searchPlaceholder="Search quarantine reasons…"
            compact
            pageSize={15}
            emptyMessage="No quarantined observations recorded."
            onRowClick={(row) =>
              openEvidence({
                kind: "observation",
                observationId: row.observation_id,
                title: `Quarantined · ${row.company_name} (${row.period_id})`,
              })
            }
          />
        </TabsContent>

        {/* Register 2: Explicit Missing & N/A */}
        <TabsContent value="missing" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#E2E8F0] bg-white p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                variant={missingFilter === "all" ? "default" : "outline"}
                size="xs"
                onClick={() => setMissingFilter("all")}
              >
                All Missing ({missingRecords.length})
              </Button>
              <Button
                variant={
                  missingFilter === "unknown_not_disclosed"
                    ? "default"
                    : "outline"
                }
                size="xs"
                onClick={() => setMissingFilter("unknown_not_disclosed")}
              >
                Unknown / Not Disclosed ({unknownMissingCount})
              </Button>
              <Button
                variant={
                  missingFilter === "not_applicable" ? "default" : "outline"
                }
                size="xs"
                onClick={() => setMissingFilter("not_applicable")}
              >
                Structurally Not Applicable ({naMissingCount})
              </Button>
            </div>
            <span className="text-[11px] text-[#475569]">
              Click any row to verify primary filing snippet & null classification.
            </span>
          </div>

          <DataTable<ObservationEvidenceModel>
            data={filteredMissingRecords}
            columns={missingColumns}
            searchColumn="metric_name"
            searchPlaceholder="Filter missing records by metric…"
            compact
            pageSize={20}
            emptyMessage="No missing observations match the selected null classification."
            onRowClick={(row) =>
              openEvidence({
                kind: "observation",
                observationId: row.observation_id,
                title: `Missing Audit · ${row.company_name} (${row.period_id})`,
              })
            }
          />
        </TabsContent>

        {/* Register 3: Validation Issues */}
        <TabsContent value="issues" className="space-y-3">
          <Card className="border-[#E2E8F0] bg-white">
            <CardContent className="flex flex-wrap items-end gap-3 p-3.5">
              <div className="min-w-[140px] space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Severity
                </label>
                <Select
                  value={issueSeverityFilter}
                  onValueChange={setIssueSeverityFilter}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">
                      All Severities ({validationIssues.length})
                    </SelectItem>
                    <SelectItem value="ERROR">
                      ERROR ({counts.validation_errors})
                    </SelectItem>
                    <SelectItem value="WARNING">
                      WARNING ({counts.validation_warnings})
                    </SelectItem>
                    <SelectItem value="INFO">
                      INFO ({counts.validation_info})
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="min-w-[180px] flex-1 space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Category
                </label>
                <Select
                  value={issueCategoryFilter}
                  onValueChange={setIssueCategoryFilter}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">All Categories</SelectItem>
                    {issueCategoryOptions.map((cat) => (
                      <SelectItem key={cat} value={cat}>
                        {cat}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="min-w-[200px] flex-1 space-y-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
                  Validation Rule ID
                </label>
                <Select
                  value={issueRuleFilter}
                  onValueChange={setIssueRuleFilter}
                >
                  <SelectTrigger className="w-full font-mono">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">All Rules</SelectItem>
                    {issueRuleOptions.map((rule) => (
                      <SelectItem key={rule} value={rule}>
                        {rule}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {issueSeverityFilter !== "ALL" ||
              issueCategoryFilter !== "ALL" ||
              issueRuleFilter !== "ALL" ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setIssueSeverityFilter("ALL");
                    setIssueCategoryFilter("ALL");
                    setIssueRuleFilter("ALL");
                  }}
                >
                  <RotateCcw className="size-3" />
                  Reset
                </Button>
              ) : null}
            </CardContent>
          </Card>

          <DataTable<ValidationIssueModel>
            data={filteredIssues}
            columns={issueColumns}
            searchColumn="message"
            searchPlaceholder="Search validation issue messages…"
            compact
            pageSize={20}
            emptyMessage="No validation issues match the selected filters."
          />
        </TabsContent>

        {/* Register 4: Scope Compatibility Matrix */}
        <TabsContent value="scopes" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#E2E8F0] bg-white p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                variant={scopeFilter === "all" ? "default" : "outline"}
                size="xs"
                onClick={() => setScopeFilter("all")}
              >
                All Series ({comparableScopes.length})
              </Button>
              <Button
                variant={scopeFilter === "comparable" ? "default" : "outline"}
                size="xs"
                onClick={() => setScopeFilter("comparable")}
              >
                Peer-Comparable ({peerComparableCount})
              </Button>
              <Button
                variant={scopeFilter === "isolated" ? "default" : "outline"}
                size="xs"
                onClick={() => setScopeFilter("isolated")}
              >
                Isolated Single-Company ({isolatedScopeCount})
              </Button>
            </div>
            <span className="text-[11px] text-[#475569]">
              Source: <code className="font-mono">v_comparable_peer_groups</code>
            </span>
          </div>

          <DataTable<ComparableSeriesItem>
            data={filteredComparableScopes}
            columns={scopeColumns}
            searchColumn="metric_name"
            searchPlaceholder="Filter comparable series by metric…"
            compact
            pageSize={20}
            emptyMessage="No series match the selected comparability filter."
            onRowClick={(row) =>
              openEvidence({
                kind: "slice",
                title: `${row.company_name} · ${row.metric_name} (${row.reporting_scope})`,
                companyId: row.company_id,
                metricId: row.metric_id,
                reportingScope: row.reporting_scope,
                scopeGroup: row.scope_group,
                methodology: `Scope compatibility perimeter '${row.scope_group}' (${row.is_peer_comparable ? `${row.peer_group_company_count} comparable peers` : "isolated single-company scope"}). Valid across ${row.valid_periods_count} quarters (${row.min_period_id}..${row.max_period_id}).`,
              })
            }
          />
        </TabsContent>

        {/* Register 5: Unresolved Limitations */}
        <TabsContent value="limitations" className="space-y-3">
          {unresolvedLimitations.length === 0 ? (
            <StateBanner
              variant="info"
              title="No unresolved limitations"
              message="All governance checks passed without active limitations."
            />
          ) : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {unresolvedLimitations.map((lim: LimitationItem) => {
                const sevStyle = SEVERITY_STYLES[lim.severity];
                return (
                  <Card key={lim.limitation_id} className="border-[#E2E8F0] bg-white">
                    <CardHeader className="gap-2 bg-slate-50/50">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge
                            variant={getSeverityBadgeVariant(lim.severity)}
                            className="gap-1 text-[10px]"
                          >
                            {lim.severity === "WARNING" ? (
                              <AlertTriangle className="size-3" />
                            ) : lim.severity === "ERROR" ? (
                              <ShieldAlert className="size-3" />
                            ) : (
                              <Info className="size-3" />
                            )}
                            {sevStyle?.label ?? lim.severity}
                          </Badge>
                          <Badge
                            variant="outline"
                            className="font-mono text-[10px]"
                          >
                            {lim.category}
                          </Badge>
                        </div>
                        <code className="font-mono text-[10px] text-[#475569]">
                          {lim.limitation_id}
                        </code>
                      </div>
                      <CardTitle className="text-sm">{lim.title}</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-3">
                      <p className="text-xs leading-relaxed text-[#0F172A]">
                        {lim.description}
                      </p>

                      {(lim.affected_entities &&
                        lim.affected_entities.length > 0) ||
                      (lim.affected_periods &&
                        lim.affected_periods.length > 0) ? (
                        <div className="flex flex-wrap items-center gap-1.5 border-t border-[#E2E8F0] pt-2.5">
                          {lim.affected_entities?.map((entity) => (
                            <Badge
                              key={entity}
                              variant="secondary"
                              className="gap-1 font-mono text-[10px]"
                            >
                              <Layers className="size-2.5 text-[#475569]" />
                              {getCompanyName(entity, entity)}
                            </Badge>
                          ))}
                          {lim.affected_periods?.map((p) => (
                            <Badge
                              key={p}
                              variant="outline"
                              className="font-mono text-[10px]"
                            >
                              {formatPeriodShort(p)} · {p}
                            </Badge>
                          ))}
                        </div>
                      ) : null}
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
