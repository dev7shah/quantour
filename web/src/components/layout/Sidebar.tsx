"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChartNoAxesCombined } from "lucide-react";
import { NAV_ITEMS } from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { useLocalMarketBrowser } from "@/lib/localMarket";
import { cn } from "@/lib/utils";

const sections = [
  { label: "Markets", links: [
    ["/", "Overview"], ["/markets", "Market Watch"], ["/corporate", "Corporate"], ["/macro", "Macro & RBI"], ["/regulatory", "Banking & TRAI"], ["/benchmarking", "Compare peers"], ["/companies", "Companies"],
  ] },
  { label: "Research", links: [
    ["/analyst", "AI Analyst"], ["/intelligence", "Insights"], ["/reports", "Reports"],
  ] },
  { label: "Data", links: [
    ["/evidence", "Sources"], ["/integrity", "Data quality"], ["/operations", "Operations"], ["/evaluation-lab", "AI evaluation"],
  ] },
] as const;

export function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { buildHref } = useGlobalFilters();
  const localMarket = useLocalMarketBrowser();

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-rail text-slate-300">
      <Link
        href={buildHref("/")}
        onClick={onNavigate}
        className="flex h-[65px] shrink-0 items-center gap-3 border-b border-white/10 px-5 text-white"
      >
        <span className="grid size-8 shrink-0 place-items-center rounded-md bg-[#275ce5]">
          <ChartNoAxesCombined aria-hidden="true" className="size-[19px]" strokeWidth={2.1} />
        </span>
        <span className="text-[19px] font-semibold tracking-[-0.04em]">Quantour</span>
      </Link>

      <nav aria-label="Primary navigation" className="space-y-6 px-3 py-5">
        {sections.map(({ label, links }) => (
          <section key={label} aria-label={label}>
            <h2 className="mb-2 px-2.5 text-[10px] font-semibold tracking-[0.12em] text-slate-400 uppercase">
              {label}
            </h2>
            <div className="space-y-1">
              {links.map(([href, name]) => {
                if (href === "/markets" && !localMarket) return null;
                const item = NAV_ITEMS.find((candidate) => candidate.href === href);
                if (!item) return null;
                const Icon = item.icon;
                const active = pathname === href || (href !== "/" && pathname.startsWith(`${href}/`));
                return (
                  <Link
                    key={href}
                    href={buildHref(href)}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "relative flex min-h-9 items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium transition-colors",
                      active ? "bg-[#22375a] text-white" : "text-slate-300 hover:bg-white/[0.07] hover:text-white",
                    )}
                  >
                    {active && <span aria-hidden="true" className="absolute top-2 bottom-2 left-0 w-0.5 rounded-r bg-blue-400" />}
                    <Icon aria-hidden="true" className={cn("size-4 shrink-0", active ? "text-blue-300" : "text-slate-400")} />
                    {name}
                  </Link>
                );
              })}
            </div>
          </section>
        ))}
      </nav>
    </div>
  );
}

export function Sidebar() {
  return (
    <aside className="hidden lg:sticky lg:top-0 lg:block lg:h-dvh lg:w-[208px] lg:shrink-0">
      <SidebarContent />
    </aside>
  );
}
