"use client";

import { BookOpen, FileSearch, Info } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { cn } from "@/lib/utils";

export interface MethodologyPopoverProps {
  title: string;
  formula?: string | null;
  methodology?: string | null;
  scopeLabel?: string | null;
  limitations?: string[] | null;
  sourcesCount?: number;
  onInspectSources?: () => void;
  triggerLabel?: string;
  align?: "start" | "center" | "end";
  className?: string;
}

export function MethodologyPopover({
  title,
  formula,
  methodology,
  scopeLabel,
  limitations,
  sourcesCount,
  onInspectSources,
  triggerLabel = "Method",
  align = "end",
  className,
}: MethodologyPopoverProps) {
  const cleanLimitations = (limitations ?? []).filter(
    (item) => typeof item === "string" && item.trim().length > 0,
  );

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="xs"
          aria-label={`Methodology and formula for ${title}`}
          className={cn(
            "h-6 gap-1 rounded border border-transparent px-1.5 text-[11px] text-[#475569] hover:border-[#E2E8F0] hover:bg-slate-50 hover:text-[#0F172A]",
            className,
          )}
        >
          <Info className="size-3 shrink-0" />
          {triggerLabel ? <span>{triggerLabel}</span> : null}
        </Button>
      </PopoverTrigger>
      <PopoverContent align={align} className="w-80 space-y-2.5 p-3.5">
        <div className="flex items-start justify-between gap-2 border-b border-[#E2E8F0] pb-2">
          <div className="space-y-1">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
              <BookOpen className="size-3.5 text-[#1D4ED8]" />
              <span>{title}</span>
            </div>
            {scopeLabel ? (
              <Badge variant="outline" className="font-mono text-[10px]">
                {scopeLabel}
              </Badge>
            ) : null}
          </div>
        </div>

        {formula ? (
          <div className="space-y-1">
            <div className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
              Formula
            </div>
            <div className="rounded border border-[#E2E8F0] bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] leading-snug break-words text-[#0F172A]">
              {formula}
            </div>
          </div>
        ) : null}

        {methodology ? (
          <div className="space-y-1">
            <div className="text-[10px] font-semibold tracking-wider text-[#475569] uppercase">
              Methodology
            </div>
            <p className="text-[11px] leading-relaxed text-[#475569]">
              {methodology}
            </p>
          </div>
        ) : null}

        {cleanLimitations.length > 0 ? (
          <div className="space-y-1">
            <div className="text-[10px] font-semibold tracking-wider text-amber-800 uppercase">
              Caveats &amp; Limitations
            </div>
            <ul className="space-y-1 rounded border border-amber-200/80 bg-amber-50/50 px-2.5 py-2 text-[11px] leading-snug text-amber-950">
              {cleanLimitations.map((item, idx) => (
                <li key={idx} className="flex items-start gap-1.5">
                  <span
                    aria-hidden="true"
                    className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-amber-600"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {(sourcesCount !== undefined || onInspectSources) && (
          <div className="flex items-center justify-between border-t border-[#E2E8F0] pt-2">
            <span className="font-mono text-[10px] text-[#475569] tabular-nums">
              {sourcesCount !== undefined
                ? `${sourcesCount} primary source${sourcesCount === 1 ? "" : "s"}`
                : "Audited provenance"}
            </span>
            {onInspectSources ? (
              <Button
                variant="outline"
                size="xs"
                onClick={onInspectSources}
                className="h-6 gap-1 text-[11px]"
              >
                <FileSearch className="size-3" />
                <span>Inspect Sources</span>
              </Button>
            ) : null}
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}
