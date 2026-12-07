"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  ChevronDown,
  ChevronUp,
  Compass,
  Database,
  FileCheck2,
  ShieldCheck,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export interface RecruiterDemoBarProps {
  industryId: string;
  buildHref: (
    targetPathname: string,
    extraParams?: Record<string, string | null | undefined>,
  ) => string;
  deploymentMode?: string;
  deploymentPolicy?: string;
  dataOrigin?: string;
  isSyntheticDemo?: boolean;
  ragRetrievalMode?: string;
  periodCount?: number;
}

const TOUR_STEPS = [
  {
    step: "1. Overview",
    title: "Market Boundaries & KPIs",
    href: "/",
    description:
      "Inspect covered aggregates (`is_full_market_total = false`), TRAI/RBI regulatory series, and verified leaderboards.",
  },
  {
    step: "2. Benchmarks",
    title: "Comparability & Additivity",
    href: "/benchmarking",
    description:
      "Trigger live HTTP 422 guards on non-summable ratios and compare scope-isolated peers cleanly.",
  },
  {
    step: "3. Deep-Dive",
    title: "Missingness & Accounting Wedges",
    href: "/companies",
    description:
      "Examine preserved missing periods, Ind AS 116 lease wedges, CAGR horizon gates, and YoY growth decomposition.",
  },
  {
    step: "4. Intelligence",
    title: "AI Analyst, RAG & Briefings",
    href: "/analyst",
    description:
      "Run guarded Text-to-SQL & BM25/Hybrid queries, audit provenance in Evidence, and verify /reports.",
  },
] as const;

export function RecruiterDemoBar({
  industryId,
  buildHref,
  deploymentMode = "local",
  deploymentPolicy = "owner_full_data",
  dataOrigin = "local_research",
  isSyntheticDemo = false,
  ragRetrievalMode = "auto",
  periodCount = 6,
}: RecruiterDemoBarProps) {
  const [expanded, setExpanded] = useState(false);

  const modeBadgeLabel = isSyntheticDemo
    ? "Synthetic Demo Dataset"
    : deploymentMode === "public"
      ? deploymentPolicy === "owner_full_data"
        ? "Public Real-Data Warehouse"
        : "Public Strict Snapshot"
      : "Local Research Workspace";

  return (
    <section
      aria-label="Guided platform walkthrough"
      className="no-print rounded-md border border-[#CBD5E1] bg-slate-50/80 px-3.5 py-2.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs text-[#334155]">
          <span className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
            <Compass className="size-3.5 text-[#1D4ED8]" />
            Platform Tour
          </span>
          <Badge variant="outline" className="bg-white font-mono text-[10px]">
            <Database className="mr-1 size-3 text-[#475569]" />
            2 Verticals · {periodCount} Quarters (2025-Q2 – 2026-Q3)
          </Badge>
          <Badge
            variant={isSyntheticDemo ? "warning" : deploymentMode === "public" ? "primary" : "secondary"}
            className="font-mono text-[10px]"
          >
            <ShieldCheck className="mr-1 size-3" />
            {modeBadgeLabel}
          </Badge>
          <span className="hidden text-[11px] text-[#64748B] xl:inline">
            Active: <strong className="font-medium text-[#0F172A]">{industryId}</strong> · Origin:{" "}
            <span className="font-mono">{dataOrigin}</span> · RAG:{" "}
            <span className="font-mono">{ragRetrievalMode}</span> · Zero mandatory paid LLM
          </span>
        </div>

        <div className="flex items-center gap-2">
          <Link
            href={buildHref("/integrity")}
            className="hidden items-center gap-1 text-[11px] font-medium text-[#1D4ED8] hover:underline sm:inline-flex"
          >
            <FileCheck2 className="size-3" />
            Coverage & Gaps
          </Link>
          <Button
            type="button"
            variant="outline"
            size="xs"
            onClick={() => setExpanded((prev) => !prev)}
            className="h-6 gap-1 bg-white text-[11px]"
          >
            <span>{expanded ? "Hide Tour" : "Walkthrough (4 Steps)"}</span>
            {expanded ? (
              <ChevronUp className="size-3" />
            ) : (
              <ChevronDown className="size-3" />
            )}
          </Button>
        </div>
      </div>

      {expanded ? (
        <div className="mt-3 border-t border-[#E2E8F0] pt-3">
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-4">
            {TOUR_STEPS.map((item) => (
              <Link
                key={item.href}
                href={buildHref(item.href)}
                className={cn(
                  "group rounded border border-[#E2E8F0] bg-white p-2.5 transition-colors hover:border-[#1D4ED8]/50 hover:bg-blue-50/30",
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[10px] font-semibold text-[#1D4ED8] uppercase">
                    {item.step}
                  </span>
                  <ArrowRight className="size-3 text-[#64748B] transition-transform group-hover:translate-x-0.5 group-hover:text-[#1D4ED8]" />
                </div>
                <div className="mt-0.5 text-xs font-semibold text-[#0F172A]">
                  {item.title}
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-[#475569]">
                  {item.description}
                </p>
              </Link>
            ))}
          </div>
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#475569]">
            <span>
              Honesty contract: Deterministic analytical guardrails, explicit missing/quarantined gaps,
              non-causal correlation caveats, and preserved source provenance and licensing metadata.
            </span>
            <div className="flex flex-wrap items-center gap-3 font-medium">
              <Link href={buildHref("/intelligence")} className="text-[#1D4ED8] hover:underline">
                Insights →
              </Link>
              <Link href={buildHref("/evidence")} className="text-[#1D4ED8] hover:underline">
                Evidence Explorer →
              </Link>
              <Link href={buildHref("/evaluation-lab")} className="text-[#1D4ED8] hover:underline">
                Evaluation Lab →
              </Link>
              <Link href={buildHref("/reports")} className="text-[#1D4ED8] hover:underline">
                Research Studio →
              </Link>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
