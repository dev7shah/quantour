"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowUpRight, CircleAlert, FileSearch, MessageSquareText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { cn } from "@/lib/utils";

export function OverviewHeader({
  title, summary, period, scope, analystHref, actions,
}: {
  title: string;
  summary: string;
  period: string;
  scope: string;
  analystHref: string;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-5 gap-y-3">
      <div>
        <div className="mb-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-slate-600">
          <span className="rounded bg-[#e7edf8] px-2 py-0.5 font-semibold text-[#28466e] tabular-nums">{period}</span>
          <span>{scope}</span>
        </div>
        <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[32px]">{title}</h1>
        <p className="mt-1.5 text-[13px] leading-relaxed text-slate-600">{summary}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {actions}
        <Button asChild size="sm" className="h-9 gap-2 rounded-md px-3.5 shadow-none">
          <Link href={analystHref}>
            <MessageSquareText className="size-4" />
            Ask Analyst
          </Link>
        </Button>
      </div>
    </div>
  );
}

export function OverviewNotice({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-200 bg-[#fff9eb] px-3 py-2 text-xs leading-relaxed text-[#76460f]" role="status">
      <p className="flex min-w-0 items-start gap-2">
        <CircleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
        <span>{children}</span>
      </p>
      {onRetry && <button type="button" onClick={onRetry} className="cursor-pointer font-semibold underline underline-offset-2">Reconnect</button>}
    </div>
  );
}

export function OverviewSections({ sectorLabel }: { sectorLabel: string }) {
  return (
    <nav aria-label="On this dashboard" className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-[#dce3ed] pb-2.5 text-xs font-medium text-slate-600">
      <a href="#financials" className="font-semibold text-cobalt hover:underline">Financials</a>
      <a href="#market-context" className="hover:text-cobalt hover:underline">{sectorLabel}</a>
      <a href="#research-highlights" className="hover:text-cobalt hover:underline">Research highlights</a>
      <a href="#data-coverage" className="hover:text-cobalt hover:underline">Data coverage</a>
      <a href="#dashboard-guide" className="ml-auto hover:text-cobalt hover:underline">Guide</a>
    </nav>
  );
}

export function MetricSelect<T extends string>({
  label, value, options, onChange,
}: {
  label: string;
  value: T;
  options: ReadonlyArray<{ id: T; label: string }>;
  onChange: (value: T) => void;
}) {
  return (
    <Select
      value={value}
      onValueChange={(id) => {
        const option = options.find((item) => item.id === id);
        if (option) onChange(option.id);
      }}
    >
      <SelectTrigger aria-label={label} className="min-w-0 rounded-[5px] border-[#dce3ed] px-2.5 text-xs">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => <SelectItem key={option.id} value={option.id}>{option.label}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}

export function IndexToggle({ indexed, onChange }: { indexed: boolean; onChange: (value: boolean) => void }) {
  return (
    <div aria-label="Chart scale" role="group" className="flex items-center rounded-md border border-[#e1e7f0] bg-[#f5f7fb] p-0.5">
      {[false, true].map((mode) => (
        <button
          key={String(mode)}
          type="button"
          title={mode ? "Normalize each company to 100 at its starting quarter" : "Use reported financial units"}
          aria-pressed={indexed === mode}
          onClick={() => onChange(mode)}
          className={cn(
            "cursor-pointer rounded-[4px] px-2 py-1 text-[11px] font-medium whitespace-nowrap",
            indexed === mode ? "bg-white text-[#172840] shadow-xs" : "text-slate-600 hover:text-slate-900",
          )}
        >
          {mode ? "Indexed" : "Reported"}
        </button>
      ))}
    </div>
  );
}

export function ComparePeersLink({ href }: { href: string }) {
  return (
    <Link href={href} className="inline-flex items-center gap-1 text-xs font-semibold text-cobalt hover:underline">
      Compare peers <ArrowUpRight aria-hidden="true" className="size-3.5" />
    </Link>
  );
}

export function InspectPeerButton({ name, onClick }: { name: string; onClick: () => void }) {
  return (
    <Button variant="ghost" size="icon" className="size-7 text-slate-500 hover:text-cobalt" title={`Sources for ${name}`} aria-label={`Sources for ${name}`} onClick={onClick}>
      <FileSearch aria-hidden="true" className="size-3.5" />
    </Button>
  );
}
