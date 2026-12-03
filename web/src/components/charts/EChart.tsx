"use client";

import dynamic from "next/dynamic";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { EChartProps } from "./EChartCanvas";

export type { EChartProps } from "./EChartCanvas";

const DynamicEChartCanvas = dynamic<EChartProps>(
  () => import("./EChartCanvas").then((mod) => mod.EChartCanvas),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-full min-h-[180px] w-full items-center justify-center rounded border border-dashed border-[#E2E8F0] bg-slate-50/60 p-4">
        <Skeleton className="h-full w-full rounded" />
      </div>
    ),
  },
);

export function EChart(props: EChartProps) {
  const heightStyle =
    typeof props.height === "number" ? `${props.height}px` : (props.height ?? "300px");

  return (
    <div
      style={{ minHeight: heightStyle }}
      className={cn("w-full min-w-0", props.className)}
    >
      <DynamicEChartCanvas {...props} />
    </div>
  );
}
