"use client";

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { DiagnosticMessageModel } from "@/lib/api/types";
import { SEVERITY_STYLES } from "@/lib/constants";
import { cn } from "@/lib/utils";

export interface DiagnosticsPanelProps {
  title?: string;
  diagnostics?: DiagnosticMessageModel[];
  limitations?: string[];
  defaultExpanded?: boolean;
  showWhenEmpty?: boolean;
  className?: string;
}

function formatDetailValue(val: unknown): string {
  if (val === null || val === undefined) return "null";
  if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") {
    return String(val);
  }
  if (Array.isArray(val)) {
    return val.map((v) => formatDetailValue(v)).join(", ");
  }
  try {
    return JSON.stringify(val);
  } catch {
    return String(val);
  }
}

export function DiagnosticsPanel({
  title = "Comparability Diagnostics & Analytical Limitations",
  diagnostics,
  limitations,
  defaultExpanded = true,
  showWhenEmpty = false,
  className,
}: DiagnosticsPanelProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  const uniqueDiagnostics = useMemo(() => {
    const seen = new Set<string>();
    const list: DiagnosticMessageModel[] = [];
    for (const d of diagnostics ?? []) {
      const key = `${d.severity}::${d.code}::${d.message}`;
      if (!seen.has(key)) {
        seen.add(key);
        list.push(d);
      }
    }
    return list;
  }, [diagnostics]);

  const uniqueLimitations = useMemo(() => {
    const seen = new Set<string>();
    const list: string[] = [];
    for (const item of limitations ?? []) {
      const trimmed = item.trim();
      if (trimmed && !seen.has(trimmed)) {
        seen.add(trimmed);
        list.push(trimmed);
      }
    }
    return list;
  }, [limitations]);

  const counts = useMemo(() => {
    let errors = 0;
    let warnings = 0;
    let info = 0;
    for (const d of uniqueDiagnostics) {
      if (d.severity === "ERROR") errors += 1;
      else if (d.severity === "WARNING") warnings += 1;
      else info += 1;
    }
    return { errors, warnings, info };
  }, [uniqueDiagnostics]);

  const totalCount = uniqueDiagnostics.length + uniqueLimitations.length;
  if (totalCount === 0 && !showWhenEmpty) {
    return null;
  }

  return (
    <section
      aria-label={title}
      className={cn("rounded-md border border-[#E2E8F0] bg-white", className)}
    >
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-left transition-colors hover:bg-slate-50/70"
      >
        <div className="flex items-center gap-2">
          {expanded ? (
            <ChevronDown className="size-3.5 shrink-0 text-[#475569]" />
          ) : (
            <ChevronRight className="size-3.5 shrink-0 text-[#475569]" />
          )}
          <span className="text-xs font-semibold tracking-tight text-[#0F172A]">
            {title}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {counts.errors > 0 ? (
            <Badge variant="destructive" className="font-mono text-[10px]">
              {counts.errors} Error{counts.errors === 1 ? "" : "s"}
            </Badge>
          ) : null}
          {counts.warnings > 0 ? (
            <Badge variant="warning" className="font-mono text-[10px]">
              {counts.warnings} Warning{counts.warnings === 1 ? "" : "s"}
            </Badge>
          ) : null}
          {counts.info > 0 ? (
            <Badge variant="default" className="font-mono text-[10px]">
              {counts.info} Info
            </Badge>
          ) : null}
          {uniqueLimitations.length > 0 ? (
            <Badge variant="outline" className="font-mono text-[10px]">
              {uniqueLimitations.length} Caveat
              {uniqueLimitations.length === 1 ? "" : "s"}
            </Badge>
          ) : null}
          {totalCount === 0 ? (
            <Badge variant="success" className="gap-1 text-[10px]">
              <ShieldCheck className="size-3" />
              <span>Clean</span>
            </Badge>
          ) : null}
        </div>
      </button>

      {expanded ? (
        <div className="space-y-3 border-t border-[#E2E8F0] px-4 py-3 text-xs">
          {totalCount === 0 ? (
            <div className="text-xs text-[#475569]">
              No active comparability warnings or analytical limitations for the
              selected parameters.
            </div>
          ) : null}

          {uniqueDiagnostics.length > 0 ? (
            <div className="space-y-2">
              <div className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Guard &amp; Coverage Diagnostics
              </div>
              <div className="divide-y divide-[#E2E8F0] rounded border border-[#E2E8F0] bg-slate-50/40">
                {uniqueDiagnostics.map((diag, idx) => {
                  const style =
                    SEVERITY_STYLES[diag.severity] ?? SEVERITY_STYLES.INFO;
                  const detailEntries = Object.entries(diag.details ?? {}).filter(
                    ([, v]) => v !== undefined && v !== null && v !== "",
                  );
                  return (
                    <div
                      key={`${diag.code}-${idx}`}
                      className="space-y-1.5 px-3 py-2.5"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={cn(
                            "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase",
                            style?.badgeClass,
                          )}
                        >
                          <span
                            className={cn(
                              "h-1.5 w-1.5 rounded-full",
                              style?.dotClass,
                            )}
                          />
                          {style?.label ?? diag.severity}
                        </span>
                        <span className="rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[#0F172A]">
                          {diag.code}
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed text-[#0F172A]">
                        {diag.message}
                      </p>
                      {detailEntries.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5 pt-0.5">
                          {detailEntries.map(([key, val]) => (
                            <span
                              key={key}
                              className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 font-mono text-[10px] text-[#475569]"
                            >
                              <span className="text-slate-400">{key}:</span>
                              <span className="text-[#0F172A]">
                                {formatDetailValue(val)}
                              </span>
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </div>
          ) : null}

          {uniqueLimitations.length > 0 ? (
            <div className="space-y-1.5">
              <div className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
                Analytical Limitations &amp; Scope Caveats
              </div>
              <ul className="space-y-1.5 rounded border border-amber-200/80 bg-amber-50/40 px-3 py-2.5 text-xs text-slate-800">
                {uniqueLimitations.map((lim, idx) => (
                  <li key={idx} className="flex items-start gap-2 leading-relaxed">
                    <span
                      aria-hidden="true"
                      className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-600"
                    />
                    <span>{lim}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
