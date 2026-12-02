import * as React from "react";
import { cn } from "@/lib/utils";

export function Input({
  className,
  type = "text",
  ...props
}: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "flex h-8 w-full rounded-md border border-[#CBD5E1] bg-white px-2.5 py-1 text-xs text-[#0F172A] placeholder:text-slate-400 transition-colors file:border-0 file:bg-transparent file:text-xs file:font-medium focus-visible:border-[#1D4ED8] focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-[#1D4ED8]/20 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:opacity-60",
        className,
      )}
      {...props}
    />
  );
}
