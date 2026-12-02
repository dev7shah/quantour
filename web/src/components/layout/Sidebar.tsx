"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Database, Lock } from "lucide-react";
import { useDatasetMeta, useHealth, useIndustries } from "@/lib/api/queries";
import { NAV_ITEMS } from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { cn } from "@/lib/utils";

interface SidebarContentProps {
  onNavigate?: () => void;
}

export function SidebarContent({ onNavigate }: SidebarContentProps) {
  const pathname = usePathname();
  const { buildHref, industryId } = useGlobalFilters();
  const { data: health } = useHealth();
  const { data: datasetMeta } = useDatasetMeta();
  const { data: industries } = useIndustries();

  const activeIndustries = industries?.items ?? [];
  const currentIndustry = activeIndustries.find(
    (item) => item.industry_id === industryId,
  );

  const versionTag =
    health?.dataset_version ?? datasetMeta?.dataset_version ?? null;

  return (
    <div className="flex h-full flex-col bg-[#0B1120] text-slate-200 select-none">
      {/* Brand header */}
      <div className="flex h-12 items-center justify-between border-b border-slate-800/90 px-4">
        <Link
          href={buildHref("/")}
          onClick={onNavigate}
          className="flex items-center gap-2.5 rounded-sm focus-visible:outline-2 focus-visible:outline-[#1D4ED8]"
        >
          <div className="flex h-6 w-6 items-center justify-center rounded border border-blue-500/40 bg-[#1D4ED8]/20 font-mono text-xs font-semibold text-blue-300">
            Q
          </div>
          <div className="flex flex-col">
            <span className="text-[13px] font-semibold tracking-tight text-white">
              QUANTOUR
            </span>
            <span className="text-[10px] font-medium tracking-wider text-slate-400 uppercase">
              Research Terminal
            </span>
          </div>
        </Link>
      </div>

      {/* Active vertical status */}
      <div className="border-b border-slate-800/80 px-4 py-2.5">
        <div className="flex items-center justify-between text-[10px] font-medium tracking-wider text-slate-400 uppercase">
          <span>Active Vertical</span>
          <span className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            {industryId === "banking" ? "Banking Active" : "Telecom Active"}
          </span>
        </div>
        <p className="mt-1 truncate text-xs font-medium text-slate-200">
          {currentIndustry?.industry_name ??
            (industryId === "banking" ? "Indian Banking" : "Indian Telecommunications")}
        </p>
        <p className="mt-0.5 text-[11px] text-slate-400">
          {activeIndustries.length > 0
            ? `${activeIndustries.length} implemented industry ${activeIndustries.length === 1 ? "adapter" : "adapters"}`
            : "Only implemented verticals active"}
        </p>
      </div>

      {/* Primary navigation */}
      <nav aria-label="Primary sections" className="flex-1 space-y-0.5 px-2.5 py-3">
        <div className="px-2 pb-1.5 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
          Workspaces
        </div>
        {NAV_ITEMS.map((item) => {
          const isActive =
            item.href === "/"
              ? pathname === "/"
              : pathname === item.href || pathname.startsWith(`${item.href}/`);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={buildHref(item.href)}
              onClick={onNavigate}
              aria-current={isActive ? "page" : undefined}
              className={cn(
                "group relative flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-blue-400",
                isActive
                  ? "bg-slate-800/90 text-white"
                  : "text-slate-300 hover:bg-slate-800/50 hover:text-white",
              )}
            >
              {isActive ? (
                <span
                  aria-hidden="true"
                  className="absolute inset-y-1.5 left-0 w-0.5 rounded-r bg-[#1D4ED8]"
                />
              ) : null}
              <Icon
                className={cn(
                  "size-4 shrink-0 transition-colors",
                  isActive
                    ? "text-blue-400"
                    : "text-slate-400 group-hover:text-slate-200",
                )}
              />
              <span className="truncate">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      {/* Read-only provenance footer */}
      <div className="border-t border-slate-800/90 p-3.5 text-[11px]">
        <div className="flex items-center justify-between gap-2 rounded border border-slate-800 bg-slate-900/80 px-2.5 py-2">
          <div className="flex items-center gap-1.5 text-slate-300">
            <Lock className="size-3 shrink-0 text-emerald-400" />
            <span className="font-mono text-[10px] font-semibold tracking-wide text-slate-200">
              READ-ONLY DUCKDB
            </span>
          </div>
        </div>
        <div className="mt-2.5 flex items-center justify-between text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <Database className="size-3 text-slate-500" />
            <span>Snapshot</span>
          </span>
          <span className="font-mono text-[11px] text-slate-300 tabular-nums">
            {versionTag ? versionTag.slice(0, 10) : "—"}
          </span>
        </div>
        {datasetMeta?.counts ? (
          <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
            <span>Audited obs.</span>
            <span className="font-mono text-slate-300 tabular-nums">
              {datasetMeta.counts.observations_valid}/
              {datasetMeta.counts.observations_total} valid
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function Sidebar() {
  return (
    <aside
      aria-label="Primary navigation rail"
      className="hidden lg:sticky lg:top-0 lg:flex lg:h-screen lg:w-60 lg:shrink-0 lg:flex-col lg:border-r lg:border-slate-800"
    >
      <SidebarContent />
    </aside>
  );
}
