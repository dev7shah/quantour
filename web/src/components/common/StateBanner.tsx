"use client";

import type { ReactNode } from "react";
import {
  AlertOctagon,
  AlertTriangle,
  FileWarning,
  Inbox,
  Info,
  ShieldAlert,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

export interface LoadingBlockProps {
  title?: string;
  rows?: number;
  className?: string;
}

export function LoadingBlock({
  title,
  rows = 3,
  className,
}: LoadingBlockProps) {
  const rowCount = Math.max(1, rows);
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={title ?? "Loading analytical data"}
      className={cn(
        "rounded-md border border-[#E2E8F0] bg-white p-4",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-3 border-b border-[#E2E8F0] pb-2.5">
        {title ? (
          <span className="text-xs font-medium text-[#475569]">{title}</span>
        ) : (
          <Skeleton className="h-3.5 w-44" />
        )}
        <Skeleton className="h-3.5 w-16" />
      </div>
      <div className="mt-3 space-y-2.5">
        {Array.from({ length: rowCount }).map((_, idx) => (
          <div key={idx} className="flex items-center gap-3">
            <Skeleton className="h-3 w-24 shrink-0" />
            <Skeleton
              className={cn(
                "h-3 flex-1",
                idx % 2 === 1 ? "max-w-[78%]" : "max-w-full",
              )}
            />
          </div>
        ))}
      </div>
    </div>
  );
}

export type StateBannerVariant =
  | "empty"
  | "error"
  | "insufficient_data"
  | "blocked"
  | "info"
  | "warning";

export interface StateBannerProps {
  variant: StateBannerVariant;
  title: string;
  message: string;
  code?: string;
  actionLabel?: string;
  onAction?: () => void;
  className?: string;
  children?: ReactNode;
}

const VARIANT_STYLES: Record<
  StateBannerVariant,
  {
    container: string;
    iconColor: string;
    codeClass: string;
    Icon: typeof Info;
  }
> = {
  empty: {
    container: "border-[#E2E8F0] bg-slate-50/80 text-[#0F172A]",
    iconColor: "text-slate-500",
    codeClass: "border-slate-300 bg-white text-slate-700",
    Icon: Inbox,
  },
  error: {
    container: "border-rose-200 bg-rose-50/80 text-rose-950",
    iconColor: "text-rose-600",
    codeClass: "border-rose-300 bg-white text-rose-800",
    Icon: AlertOctagon,
  },
  blocked: {
    container: "border-rose-300 bg-rose-50/90 text-rose-950",
    iconColor: "text-rose-700",
    codeClass: "border-rose-300 bg-white text-rose-900",
    Icon: ShieldAlert,
  },
  insufficient_data: {
    container: "border-amber-200 bg-amber-50/60 text-slate-900",
    iconColor: "text-amber-700",
    codeClass: "border-amber-300 bg-white text-amber-900",
    Icon: FileWarning,
  },
  warning: {
    container: "border-amber-200 bg-amber-50/80 text-amber-950",
    iconColor: "text-amber-700",
    codeClass: "border-amber-300 bg-white text-amber-900",
    Icon: AlertTriangle,
  },
  info: {
    container: "border-blue-200 bg-blue-50/60 text-slate-900",
    iconColor: "text-[#1D4ED8]",
    codeClass: "border-blue-200 bg-white text-[#1D4ED8]",
    Icon: Info,
  },
};

export function StateBanner({
  variant,
  title,
  message,
  code,
  actionLabel,
  onAction,
  className,
  children,
}: StateBannerProps) {
  const style = VARIANT_STYLES[variant];
  const Icon = style.Icon;

  return (
    <div
      role={variant === "error" || variant === "blocked" ? "alert" : "status"}
      className={cn(
        "flex flex-col gap-2 rounded-md border px-3.5 py-3 text-xs",
        style.container,
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          <Icon className={cn("mt-0.5 size-4 shrink-0", style.iconColor)} />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold tracking-tight">{title}</span>
              {code ? (
                <span
                  className={cn(
                    "inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold",
                    style.codeClass,
                  )}
                >
                  {code}
                </span>
              ) : null}
            </div>
            <p className="text-xs leading-relaxed text-[#475569]">{message}</p>
            {children}
          </div>
        </div>
        {actionLabel && onAction ? (
          <Button
            variant="outline"
            size="xs"
            onClick={onAction}
            className="shrink-0 bg-white"
          >
            {actionLabel}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
