"use client";

import { useState, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { EvidenceProvider } from "@/components/evidence/context";
import { TooltipProvider } from "@/components/ui/tooltip";
import { shouldRetryQuantourQuery } from "@/lib/api/queries";
import { FilterProvider } from "@/lib/filters";

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 2 * 60 * 1000,
            refetchOnWindowFocus: false,
            retry: shouldRetryQuantourQuery,
          },
        },
      }),
  );

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={180}>
        <FilterProvider>
          <EvidenceProvider>{children}</EvidenceProvider>
        </FilterProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
