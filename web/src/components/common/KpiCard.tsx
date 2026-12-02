"use client";

import type { ReactNode } from "react";
import { FileSearch } from "lucide-react";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { MethodologyPopover } from "./MethodologyPopover";

export type KpiDeltaTone = "positive" | "negative" | "neutral";

export interface KpiCardProps {
  label: string;
  value: ReactNode;
  subtext?: ReactNode;
  delta?: ReactNode;
  deltaTone?: KpiDeltaTone;
  badge?: string;
  badgeVariant?: BadgeProps["variant"];
  scopeLabel?: string;
  methodology?: string;
  formula?: string;
  limitations?: string[];
  sourcesCount?: number;
  onInspectEvidence?: () => void;
  className?: string;
}

const DELTA_TONE_CLASSES: Record<KpiDeltaTone, string> = {
  positive: "border-emerald-200 bg-emerald-50 text-emerald-800",
  negative: "border-rose-200 bg-rose-50 text-rose-800",
  neutral: "border-[#E2E8F0] bg-slate-100 text-[#475569]",
};

export function KpiCard({
  label,
  value,
  subtext,
  delta,
  deltaTone = "neutral",
  badge,
  badgeVariant = "secondary",
  scopeLabel,
  methodology,
  formula,
  limitations,
  sourcesCount,
  onInspectEvidence,
  className,
}: KpiCardProps) {
  const hasMethodInfo = Boolean(
    methodology || formula || (limitations && limitations.length > 0),
  );

  return (
    <div
      className={cn(
        "flex flex-col justify-between gap-2.5 rounded-md border border-[#E2E8F0] bg-white p-3.5",
        className,
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
              {label}
            </span>
            {badge ? (
              <Badge variant={badgeVariant} className="text-[10px]">
                {badge}
              </Badge>
            ) : null}
          </div>
        </div>
        {hasMethodInfo ? (
          <MethodologyPopover
            title={label}
            formula={formula}
            methodology={methodology}
            scopeLabel={scopeLabel}
            limitations={limitations}
            sourcesCount={sourcesCount}
            onInspectSources={onInspectEvidence}
            triggerLabel=""
          />
        ) : null}
      </div>

      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="font-mono text-xl font-semibold tracking-tight text-[#0F172A] tabular-nums">
          {value}
        </div>
        {delta ? (
          <span
            className={cn(
              "inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[11px] font-medium tabular-nums",
              DELTA_TONE_CLASSES[deltaTone],
            )}
          >
            {delta}
          </span>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0]/80 pt-2">
        <div className="min-w-0 flex-1 space-y-0.5">
          {subtext ? (
            <div className="text-[11px] leading-snug text-[#475569]">
              {subtext}
            </div>
          ) : null}
          {scopeLabel ? (
            <div className="truncate font-mono text-[10px] text-slate-500">
              {scopeLabel}
            </div>
          ) : null}
        </div>
        {onInspectEvidence ? (
          <Button
            variant="outline"
            size="xs"
            onClick={onInspectEvidence}
            className="h-6 shrink-0 gap-1 px-2 text-[11px] text-[#475569] hover:text-[#0F172A]"
          >
            <FileSearch className="size-3" />
            <span>Evidence</span>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
