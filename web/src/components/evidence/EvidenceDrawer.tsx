"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  ChevronRight,
  Code2,
  FileSearch,
  Layers,
  ShieldCheck,
} from "lucide-react";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  useObservationDetail,
  useObservationEvidence,
} from "@/lib/api/queries";
import type { ObservationEvidenceModel } from "@/lib/api/types";
import {
  getCompanyColor,
  getScopeGroupShortLabel,
  VALIDATION_STATUS_STYLES,
} from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { formatMetricValue, formatPeriodShort } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useEvidenceDrawer } from "./context";
import { ObservationAuditCard } from "./ObservationAuditCard";
import { SourceReferenceCard } from "./SourceReferenceCard";
import type { EvidenceDrawerTarget } from "./types";

function FormulaAndMethodologyBox({
  formula,
  methodology,
}: {
  formula?: string;
  methodology?: string;
}) {
  if (!formula && !methodology) return null;

  return (
    <div className="space-y-2.5 rounded-md border border-[#E2E8F0] bg-white p-3.5">
      {methodology ? (
        <div>
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
            Deterministic Methodology
          </div>
          <p className="text-xs leading-relaxed text-[#0F172A]">
            {methodology}
          </p>
        </div>
      ) : null}

      {formula ? (
        <div>
          <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-[#475569]">
            <Code2 className="size-3 text-[#1D4ED8]" />
            <span>Formula</span>
          </div>
          <pre className="overflow-x-auto rounded border border-[#E2E8F0] bg-[#F6F8FA] px-2.5 py-2 font-mono text-[11px] text-[#0F172A]">
            {formula}
          </pre>
        </div>
      ) : null}
    </div>
  );
}

function ObservationDetailBody({
  observationId,
  enabled,
  onNavigate,
}: {
  observationId: string;
  enabled: boolean;
  onNavigate: () => void;
}) {
  const { data, isLoading, isError, error, refetch } = useObservationDetail(
    observationId,
    { enabled: enabled && Boolean(observationId) },
  );

  if (isLoading) {
    return (
      <LoadingBlock
        title={`Loading provenance for ${observationId}…`}
        rows={6}
      />
    );
  }

  if (isError) {
    return (
      <StateBanner
        variant="error"
        title="Failed to load observation provenance"
        message={
          error?.message ??
          "Could not retrieve audited observation detail from FastAPI."
        }
        code={error?.code}
        actionLabel="Retry"
        onAction={() => void refetch()}
      />
    );
  }

  if (!data) {
    return (
      <StateBanner
        variant="empty"
        title="Observation not found"
        message={`No observation record matched ID '${observationId}'.`}
      />
    );
  }

  return <ObservationAuditCard observation={data} onNavigate={onNavigate} />;
}

function SliceObservationRow({
  obs,
  onInspect,
}: {
  obs: ObservationEvidenceModel;
  onInspect: (observationId: string) => void;
}) {
  const hasCanonical =
    obs.canonical_value !== null && obs.canonical_value !== undefined;
  const statusMeta = VALIDATION_STATUS_STYLES[obs.validation_status];

  return (
    <button
      type="button"
      onClick={() => onInspect(obs.observation_id)}
      className="group flex w-full items-start justify-between gap-3 rounded-md border border-[#E2E8F0] bg-white p-3 text-left transition-colors hover:border-[#1D4ED8]/50 hover:bg-slate-50/80 cursor-pointer"
    >
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <span
            className="inline-block h-2 w-2 rounded-full"
            style={{ backgroundColor: getCompanyColor(obs.company_id) }}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold text-[#0F172A]">
            {obs.company_name}
          </span>
          <span className="font-mono text-[11px] text-[#475569]">
            {formatPeriodShort(obs.period_id, obs.fiscal_period_code)} ·{" "}
            {obs.period_id}
          </span>
          <Badge
            variant={
              obs.validation_status === "valid"
                ? "success"
                : obs.validation_status === "quarantined"
                  ? "warning"
                  : "secondary"
            }
            className="gap-1 text-[10px]"
          >
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                statusMeta?.dotClass ?? "bg-slate-500",
              )}
            />
            {statusMeta?.label ?? obs.validation_status}
          </Badge>
        </div>

        <div className="text-xs font-medium text-[#0F172A]">
          {obs.metric_name}
          <span className="ml-1.5 font-mono text-[10px] text-[#475569]">
            [{obs.reporting_scope} · {getScopeGroupShortLabel(obs.scope_group)}]
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#475569]">
          <span className="font-mono text-[#0F172A]">
            {hasCanonical
              ? formatMetricValue(obs.canonical_value, obs.canonical_unit)
              : `NULL (${obs.null_reason_type ?? "missing"})`}
          </span>
          <span>·</span>
          <span className="font-mono">
            Raw: {obs.raw_value ?? "—"} {obs.raw_unit ?? ""}
          </span>
          <span>·</span>
          <span className="font-mono">
            {obs.source_id}
            {obs.source_page_number ? ` · p.${obs.source_page_number}` : ""}
          </span>
        </div>
      </div>

      <ChevronRight className="mt-1 size-4 shrink-0 text-[#475569] transition-transform group-hover:translate-x-0.5 group-hover:text-[#1D4ED8]" />
    </button>
  );
}

function SliceEvidenceBody({
  target,
  enabled,
  onInspectObservation,
}: {
  target: Extract<EvidenceDrawerTarget, { kind: "slice" }>;
  enabled: boolean;
  onInspectObservation: (observationId: string) => void;
}) {
  const { industryId } = useGlobalFilters();

  const { data, isLoading, isError, error, refetch } = useObservationEvidence(
    {
      industry_id: industryId,
      company_id: target.companyId,
      period_id: target.periodId,
      metric_id: target.metricId,
      reporting_scope: target.reportingScope,
      scope_group: target.scopeGroup,
      limit: 50,
    },
    { enabled },
  );

  const items = data?.items ?? [];

  return (
    <div className="space-y-4">
      {/* Slice scope filter badges */}
      <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-[#E2E8F0] bg-white px-3 py-2 text-[11px]">
        <Layers className="size-3.5 text-[#1D4ED8]" />
        <span className="font-semibold text-[#475569]">Slice Scope:</span>
        {target.companyId ? (
          <Badge variant="outline" className="font-mono text-[10px]">
            company={target.companyId}
          </Badge>
        ) : null}
        {target.periodId ? (
          <Badge variant="outline" className="font-mono text-[10px]">
            period={target.periodId}
          </Badge>
        ) : null}
        {target.metricId ? (
          <Badge variant="outline" className="font-mono text-[10px]">
            metric={target.metricId}
          </Badge>
        ) : null}
        {target.reportingScope ? (
          <Badge variant="outline" className="font-mono text-[10px]">
            scope={target.reportingScope}
          </Badge>
        ) : null}
        {target.scopeGroup ? (
          <Badge variant="primary" className="font-mono text-[10px]">
            scope_group={target.scopeGroup}
          </Badge>
        ) : null}
      </div>

      <FormulaAndMethodologyBox
        formula={target.formula}
        methodology={target.methodology}
      />

      {(target.diagnostics && target.diagnostics.length > 0) ||
      (target.limitations && target.limitations.length > 0) ? (
        <DiagnosticsPanel
          title="Slice Diagnostics & Limitations"
          diagnostics={target.diagnostics}
          limitations={target.limitations}
          defaultExpanded
        />
      ) : null}

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#475569]">
            Matched Observations
          </h4>
          {data ? (
            <Badge variant="secondary" className="font-mono text-[10px]">
              {items.length} of {data.total} shown
            </Badge>
          ) : null}
        </div>

        {isLoading ? (
          <LoadingBlock title="Querying matching audited observations…" rows={4} />
        ) : isError ? (
          <StateBanner
            variant="error"
            title="Unable to load slice observations"
            message={
              error?.message ?? "Failed to query /api/v1/evidence/observations."
            }
            code={error?.code}
            actionLabel="Retry"
            onAction={() => void refetch()}
          />
        ) : items.length === 0 ? (
          <StateBanner
            variant="empty"
            title="No recorded observations in slice"
            message="Zero observation rows exist in DuckDB for this exact entity/period/metric/scope combination (unrecorded coverage gap)."
          />
        ) : (
          <div className="space-y-2">
            {items.map((obs) => (
              <SliceObservationRow
                key={obs.observation_id}
                obs={obs}
                onInspect={onInspectObservation}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function SourcesEvidenceBody({
  target,
  onNavigate,
}: {
  target: Extract<EvidenceDrawerTarget, { kind: "sources" }>;
  onNavigate: () => void;
}) {
  return (
    <div className="space-y-4">
      <FormulaAndMethodologyBox
        formula={target.formula}
        methodology={target.methodology}
      />

      {(target.diagnostics && target.diagnostics.length > 0) ||
      (target.limitations && target.limitations.length > 0) ? (
        <DiagnosticsPanel
          title="Analytical Diagnostics & Limitations"
          diagnostics={target.diagnostics}
          limitations={target.limitations}
          defaultExpanded
        />
      ) : null}

      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-[#475569]">
            Cited Primary & Regulatory Sources
          </h4>
          <Badge variant="secondary" className="font-mono text-[10px]">
            {target.sources.length} source{target.sources.length === 1 ? "" : "s"}
          </Badge>
        </div>

        {target.sources.length === 0 ? (
          <StateBanner
            variant="empty"
            title="No source citations attached"
            message="No primary source references were returned for this analytical slice."
          />
        ) : (
          <div className="space-y-3">
            {target.sources.map((src, idx) => (
              <SourceReferenceCard
                key={`${src.source_id}-${src.page_number ?? "na"}-${idx}`}
                source={src}
                onNavigate={onNavigate}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function EvidenceDrawer() {
  const { target, isOpen, closeEvidence } = useEvidenceDrawer();
  const { buildHref } = useGlobalFilters();
  const [drilldown, setDrilldown] = useState<{
    forTarget: EvidenceDrawerTarget;
    observationId: string;
  } | null>(null);

  if (!isOpen || !target) {
    return null;
  }

  const activeDrilldownId =
    drilldown && drilldown.forTarget === target ? drilldown.observationId : null;

  const headerTitle = activeDrilldownId
    ? `Observation Audit · ${activeDrilldownId}`
    : target.kind === "observation"
      ? (target.title ?? "Observation Provenance Audit")
      : target.title;

  const headerSubtitle = activeDrilldownId
    ? "Drilled in from slice context — full raw-to-canonical provenance."
    : target.kind === "observation"
      ? `Audit record ${target.observationId}`
      : target.kind === "slice"
        ? "Matched observations, methodology, and primary source lineage."
        : (target.subtitle ??
          "Official filing citations, SHA-256 verification, and snippets.");

  const explorerHref =
    activeDrilldownId
      ? buildHref("/evidence", { observation_id: activeDrilldownId })
      : target.kind === "observation"
        ? buildHref("/evidence", { observation_id: target.observationId })
        : target.kind === "slice"
          ? buildHref("/evidence", {
              company_id: target.companyId,
              period_id: target.periodId,
              metric_id: target.metricId,
            })
          : buildHref("/evidence", {
              source_id: target.sources[0]?.source_id,
            });

  return (
    <Sheet open={isOpen} onOpenChange={(open) => !open && closeEvidence()}>
      <SheetContent
        side="right"
        className="flex w-full flex-col overflow-hidden bg-[#F6F8FA] p-0 sm:max-w-2xl"
      >
        <SheetHeader className="bg-white">
          <div className="flex flex-wrap items-center gap-2">
            {activeDrilldownId ? (
              <Button
                variant="ghost"
                size="xs"
                onClick={() => setDrilldown(null)}
                className="-ml-1 text-[#1D4ED8]"
              >
                <ArrowLeft className="size-3" />
                Back to slice
              </Button>
            ) : (
              <Badge variant="primary" className="gap-1 text-[10px] uppercase">
                <ShieldCheck className="size-3" />
                {target.kind === "observation"
                  ? "Observation Audit"
                  : target.kind === "slice"
                    ? "Slice Provenance"
                    : "Source Citations"}
              </Badge>
            )}
          </div>
          <SheetTitle className="mt-1 text-sm leading-snug">
            {headerTitle}
          </SheetTitle>
          <SheetDescription className="text-xs">
            {headerSubtitle}
          </SheetDescription>
        </SheetHeader>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {activeDrilldownId ? (
            <ObservationDetailBody
              observationId={activeDrilldownId}
              enabled={isOpen}
              onNavigate={closeEvidence}
            />
          ) : target.kind === "observation" ? (
            <ObservationDetailBody
              observationId={target.observationId}
              enabled={isOpen}
              onNavigate={closeEvidence}
            />
          ) : target.kind === "slice" ? (
            <SliceEvidenceBody
              target={target}
              enabled={isOpen}
              onInspectObservation={(observationId) =>
                setDrilldown({ forTarget: target, observationId })
              }
            />
          ) : (
            <SourcesEvidenceBody target={target} onNavigate={closeEvidence} />
          )}
        </div>

        <SheetFooter className="bg-white">
          <Button variant="outline" size="sm" asChild>
            <Link href={explorerHref} onClick={closeEvidence}>
              <FileSearch className="size-3.5" />
              Open in Evidence Explorer
            </Link>
          </Button>
          <Button variant="secondary" size="sm" onClick={closeEvidence}>
            Close
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
