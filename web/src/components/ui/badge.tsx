import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] font-medium leading-none tracking-tight whitespace-nowrap transition-colors",
  {
    variants: {
      variant: {
        default: "border-[#E2E8F0] bg-slate-100 text-[#0F172A]",
        primary: "border-blue-200 bg-blue-50 text-[#1D4ED8]",
        secondary: "border-[#E2E8F0] bg-white text-[#475569]",
        outline: "border-[#CBD5E1] bg-transparent text-[#0F172A]",
        destructive: "border-rose-200 bg-rose-50 text-rose-800",
        success: "border-emerald-200 bg-emerald-50 text-emerald-800",
        warning: "border-amber-200 bg-amber-50 text-amber-800",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return (
    <span
      data-slot="badge"
      className={cn(badgeVariants({ variant }), className)}
      {...props}
    />
  );
}

export { badgeVariants };
