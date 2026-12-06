"use client";

import { useState, type ReactNode } from "react";
import { EvidenceDrawer } from "@/components/evidence/EvidenceDrawer";
import {
  Sheet,
  SheetContent,
  SheetTitle,
} from "@/components/ui/sheet";
import { Sidebar, SidebarContent } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell({ children }: { children: ReactNode }) {
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  return (
    <div className="flex min-h-screen bg-workspace text-ink-primary">
      <Sidebar />

      <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
        <SheetContent
          side="left"
          showCloseButton={false}
          className="w-[244px] border-r border-slate-800 bg-rail p-0"
        >
          <SheetTitle className="sr-only">Quantour Navigation</SheetTitle>
          <SidebarContent onNavigate={() => setMobileNavOpen(false)} />
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onOpenMobileNav={() => setMobileNavOpen(true)} />
        <main className="mx-auto w-full max-w-[1536px] flex-1 px-4 py-5 sm:px-6 lg:px-7 lg:py-7">
          {children}
        </main>
      </div>

      <EvidenceDrawer />
    </div>
  );
}
