"use client";

import { useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRightLeft,
  Check,
  Copy,
  ExternalLink,
  FileSearch,
  FileText,
  Globe,
  Info,
  ShieldCheck,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import type { ObservationEvidenceModel } from "@/lib/api/types";
import {
  getCompanyColor,
  getScopeGroupLabel,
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

interface ObservationAuditCardProps {
  observation: ObservationEvidenceModel;
  onNavigate?: () => void;
  showExplorerLink?: boolean;
}

function getStatusBadgeVariant(
  status: string,
): "success" | "warning" | "secondary" | "primary" | "destructive" {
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

function getReviewBadgeVariant(
  reviewStatus: string,
): "success" | "warning" | "secondary" | "outline" {
  const norm = reviewStatus.toLowerCase();
  if (norm === "approved" || norm === "verified" || norm === "reviewed") {
    return "success";
  }
  if (norm === "needs_review") {
    return "warning";
  }
  return "secondary";
}

function getDownloadBadgeVariant(
  downloadStatus: string | null | undefined,
): "success" | "warning" | "secondary" | "destructive" {
  if (!downloadStatus) return "secondary";
  if (downloadStatus === "cached") return "success";
  if (downloadStatus === "not_published") return "warning";
  if (downloadStatus === "failed" || downloadStatus === "error") {
    return "destructive";
  }
  return "secondary";
}

export function ObservationAuditCard({
  observation,
  onNavigate,
  showExplorerLink = true,
}: ObservationAuditCardProps) {
  const { buildHref } = useGlobalFilters();
  const [copiedKey, setCopiedKey] = useState<"obs" | "sha" | null>(null);

  const hasCanonical =
    observation.canonical_value !== null &&
    observation.canonical_value !== undefined;
  const hasDocumentUrl = Boolean(
    observation.document_url && observation.document_url.trim(),
  );
  const hasLandingUrl = Boolean(
    observation.landing_page_url && observation.landing_page_url.trim(),
  );
  const hasChecksum = Boolean(
    observation.sha256_checksum && observation.sha256_checksum.trim(),
  );

  const statusMeta = VALIDATION_STATUS_STYLES[observation.validation_status];
  const companyColor = getCompanyColor(observation.company_id);

  const copyText = async (value: string, key: "obs" | "sha") => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1800);
    } catch {
      // Clipboard may be restricted.
    }
  };

  return (
    <div className="space-y-4">
      {/* Header Metadata Summary */}
      <div className="rounded-md border border-[#E2E8F0] bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className="inline-block h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: companyColor }}
                aria-hidden="true"
              />
              <span className="text-xs font-semibold text-[#0F172A]">
                {observation.company_name}
              </span>
              <span className="font-mono text-[11px] text-[#475569]">
                ({observation.company_id})
              </span>
              <span className="text-[#CBD5E1]">·</span>
              <span className="font-mono text-xs font-medium text-[#0F172A]">
                {formatPeriodShort(
                  observation.period_id,
                  observation.fiscal_period_code,
                )}{" "}
                · {observation.period_id}
              </span>
            </div>

            <h3 className="text-sm font-semibold text-[#0F172A]">
              {observation.metric_name}{" "}
              <span className="font-mono text-xs font-normal text-[#475569]">
                ({observation.metric_id})
              </span>
            </h3>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Badge
              variant={getStatusBadgeVariant(observation.validation_status)}
              className="gap-1"
            >
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  statusMeta?.dotClass ?? "bg-slate-500",
                )}
              />
              {statusMeta?.label ?? observation.validation_status}
            </Badge>
            <Badge variant={getReviewBadgeVariant(observation.review_status)}>
              Review: {observation.review_status}
            </Badge>
          </div>
        </div>

        {/* Scope & Accounting Grid */}
        <dl className="mt-3 grid grid-cols-1 gap-2 rounded border border-[#E2E8F0] bg-[#F6F8FA] p-2.5 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Reporting Scope
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] font-medium text-[#0F172A]">
              {observation.reporting_scope}
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Scope Group
            </dt>
            <dd className="mt-0.5 text-[11px] text-[#0F172A]">
              <span className="font-medium">
                {getScopeGroupLabel(observation.scope_group)}
              </span>{" "}
              <span className="font-mono text-[10px] text-[#475569]">
                ({observation.scope_group})
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Accounting Standard
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {observation.accounting_standard}
            </dd>
          </div>
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Period End Date
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {formatDate(observation.period_end_date)}
            </dd>
          </div>
        </dl>
      </div>

      {/* Canonical vs. Raw Value & Transformation Lineage */}
      <div className="rounded-md border border-[#E2E8F0] bg-white p-4">
        <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
          <ArrowRightLeft className="size-3.5 text-[#1D4ED8]" />
          <span>Value & Unit Transformation Lineage</span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded border border-[#E2E8F0] bg-[#F6F8FA] p-3">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Canonical Value & Unit
            </div>
            <div className="mt-1 font-mono text-base font-semibold tabular-nums text-[#0F172A]">
              {hasCanonical
                ? formatMetricValue(
                    observation.canonical_value,
                    observation.canonical_unit,
                  )
                : "NULL (Explicitly Missing)"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] text-[#475569]">
              Unit: {observation.canonical_unit}
              {hasCanonical
                ? ` · Exact: ${String(observation.canonical_value)}`
                : ""}
            </div>
          </div>

          <div className="rounded border border-[#E2E8F0] bg-[#F6F8FA] p-3">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Original Raw Value & Raw Unit
            </div>
            <div className="mt-1 font-mono text-base font-semibold tabular-nums text-[#0F172A]">
              {observation.raw_value && observation.raw_value.trim()
                ? observation.raw_value
                : "—"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] text-[#475569]">
              Raw Unit: {observation.raw_unit ?? "—"}
            </div>
          </div>
        </div>

        <div className="mt-3 rounded border border-[#E2E8F0] bg-slate-50/70 px-3 py-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-[#475569]">
              Transformation Factor:{" "}
              <span className="font-mono font-semibold text-[#0F172A]">
                {observation.transformation_factor !== null &&
                observation.transformation_factor !== undefined
                  ? `×${observation.transformation_factor}`
                  : "—"}
              </span>
            </span>
            <span className="font-mono text-[11px] text-[#0F172A]">
              {observation.transformation_note ?? "No scaling note recorded"}
            </span>
          </div>
        </div>
      </div>

      {/* Null Reason / Review Reason Alerts */}
      {observation.null_reason_type || observation.review_reason ? (
        <div
          className={cn(
            "rounded-md border p-3 text-xs",
            observation.validation_status === "quarantined"
              ? "border-amber-200 bg-amber-50 text-amber-950"
              : "border-slate-200 bg-slate-50 text-[#0F172A]",
          )}
        >
          <div className="flex items-start gap-2">
            {observation.validation_status === "quarantined" ? (
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-700" />
            ) : (
              <Info className="mt-0.5 size-4 shrink-0 text-[#475569]" />
            )}
            <div className="space-y-1">
              {observation.null_reason_type ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold">Null Classification:</span>
                  <Badge
                    variant={
                      observation.null_reason_type === "unknown_not_disclosed"
                        ? "destructive"
                        : "secondary"
                    }
                    className="font-mono text-[10px]"
                  >
                    {observation.null_reason_type}
                  </Badge>
                </div>
              ) : null}
              {observation.review_reason ? (
                <div>
                  <span className="font-semibold">Audit / Review Reason: </span>
                  <span>{observation.review_reason}</span>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {/* Extraction & Governance Metadata */}
      <div className="rounded-md border border-[#E2E8F0] bg-white p-4">
        <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
          <ShieldCheck className="size-3.5 text-[#1D4ED8]" />
          <span>Extraction & Audit Identifiers</span>
        </div>

        <dl className="grid grid-cols-1 gap-x-4 gap-y-2.5 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Observation ID
            </dt>
            <dd className="mt-0.5 flex items-center gap-1.5 font-mono text-[11px] text-[#0F172A] break-all">
              <span>{observation.observation_id}</span>
              <button
                type="button"
                onClick={() => copyText(observation.observation_id, "obs")}
                aria-label="Copy observation ID"
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border border-transparent text-[#475569] hover:border-[#CBD5E1] hover:bg-slate-100 hover:text-[#0F172A] cursor-pointer"
              >
                {copiedKey === "obs" ? (
                  <Check className="size-3 text-emerald-600" />
                ) : (
                  <Copy className="size-3" />
                )}
              </button>
            </dd>
          </div>

          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Extraction Method & Confidence
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {observation.extraction_method} ·{" "}
              <span className="font-semibold">
                {observation.confidence_score != null
                  ? `${(observation.confidence_score * 100).toFixed(0)}%`
                  : "Structured / N/A"}
              </span>
            </dd>
          </div>

          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Validation & Review Status
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {observation.validation_status} / {observation.review_status}
            </dd>
          </div>

          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
              Ingested At
            </dt>
            <dd className="mt-0.5 font-mono text-[11px] text-[#0F172A]">
              {formatDate(observation.ingested_at)}
            </dd>
          </div>
        </dl>
      </div>

      {/* Source Document Card */}
      <div className="rounded-md border border-[#E2E8F0] bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="primary" className="font-mono text-[10px]">
                {observation.source_id}
              </Badge>
              <Badge variant="outline" className="font-mono text-[10px]">
                {observation.source_type}
              </Badge>
              {observation.source_page_number !== null &&
              observation.source_page_number !== undefined ? (
                <Badge variant="secondary" className="font-mono text-[10px]">
                  Page {observation.source_page_number}
                </Badge>
              ) : null}
              <Badge
                variant={getDownloadBadgeVariant(observation.download_status)}
                className="text-[10px]"
              >
                {observation.download_status ?? "unknown"}
              </Badge>
            </div>
            <h4 className="text-xs font-semibold leading-snug text-[#0F172A]">
              {observation.source_title}
            </h4>
            <p className="text-[11px] text-[#475569]">
              {observation.publisher ?? "Publisher not recorded"} · Published{" "}
              <span className="font-mono">
                {formatDate(observation.publication_date)}
              </span>
            </p>
          </div>
        </div>

        <Separator className="my-3" />

        {/* SHA-256 & Local Cache */}
        <div className="space-y-1.5 text-[11px]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-[#475569]">SHA-256:</span>
            {hasChecksum ? (
              <div className="flex items-center gap-1.5">
                <code
                  className="font-mono text-[11px] text-[#0F172A] break-all"
                  title={observation.sha256_checksum ?? undefined}
                >
                  {formatChecksum(observation.sha256_checksum, 14, 10)}
                </code>
                <button
                  type="button"
                  onClick={() => copyText(observation.sha256_checksum!, "sha")}
                  aria-label="Copy source SHA-256 checksum"
                  className="inline-flex h-5 w-5 items-center justify-center rounded border border-transparent text-[#475569] hover:border-[#CBD5E1] hover:bg-slate-100 hover:text-[#0F172A] cursor-pointer"
                >
                  {copiedKey === "sha" ? (
                    <Check className="size-3 text-emerald-600" />
                  ) : (
                    <Copy className="size-3" />
                  )}
                </button>
              </div>
            ) : (
              <span className="text-[#475569]">— (Not cached locally)</span>
            )}
          </div>
          {observation.local_path ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-[#475569]">Cached File:</span>
              <code className="font-mono text-[10px] text-[#475569] break-all">
                {observation.local_path}
              </code>
            </div>
          ) : null}
        </div>

        {/* Verbatim Evidence Snippet */}
        <div className="mt-3">
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
            Verbatim Evidence Snippet
          </div>
          {observation.evidence_snippet ? (
            <blockquote className="rounded border-l-2 border-[#1D4ED8] bg-slate-50 px-3 py-2 font-mono text-[11px] leading-relaxed text-[#0F172A] break-words whitespace-pre-wrap">
              {observation.evidence_snippet}
            </blockquote>
          ) : (
            <p className="rounded border border-dashed border-[#CBD5E1] bg-slate-50 px-3 py-2 text-[11px] italic text-[#475569]">
              No verbatim text snippet recorded (e.g., structurally missing or
              not disclosed in primary source).
            </p>
          )}
        </div>

        {/* URL Actions (NEVER fabricate missing URLs) */}
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[#E2E8F0] pt-3">
          {hasDocumentUrl ? (
            <Button variant="outline" size="xs" asChild>
              <a
                href={observation.document_url!}
                target="_blank"
                rel="noopener noreferrer"
              >
                <FileText className="size-3 text-[#1D4ED8]" />
                Open Official PDF
                <ExternalLink className="size-2.5 opacity-70" />
              </a>
            </Button>
          ) : (
            <Badge variant="warning" className="text-[10px]">
              Document URL Not Published
            </Badge>
          )}

          {hasLandingUrl ? (
            <Button variant="outline" size="xs" asChild>
              <a
                href={observation.landing_page_url!}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Globe className="size-3 text-[#475569]" />
                Landing Portal
                <ExternalLink className="size-2.5 opacity-70" />
              </a>
            </Button>
          ) : null}

          {showExplorerLink ? (
            <Button variant="default" size="xs" className="ml-auto" asChild>
              <Link
                href={buildHref("/evidence", {
                  observation_id: observation.observation_id,
                })}
                onClick={onNavigate}
              >
                <FileSearch className="size-3" />
                Open in Evidence Explorer
              </Link>
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
