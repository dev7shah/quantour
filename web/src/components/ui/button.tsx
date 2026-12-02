import * as React from "react";
import { Slot } from "radix-ui";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-xs font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-3.5 [&_svg]:shrink-0 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#1D4ED8] cursor-pointer",
  {
    variants: {
      variant: {
        default:
          "bg-[#1D4ED8] text-white border border-[#1D4ED8] hover:bg-[#1E40AF]",
        secondary:
          "bg-slate-100 text-[#0F172A] border border-[#E2E8F0] hover:bg-slate-200/80",
        outline:
          "bg-white text-[#0F172A] border border-[#E2E8F0] hover:bg-slate-50",
        ghost:
          "bg-transparent text-[#475569] hover:bg-slate-100 hover:text-[#0F172A]",
        destructive:
          "bg-[#DC2626] text-white border border-[#DC2626] hover:bg-red-700",
        link: "text-[#1D4ED8] underline-offset-4 hover:underline",
      },
      size: {
        default: "h-8 px-3 py-1.5",
        xs: "h-6 px-2 text-[11px]",
        sm: "h-7 px-2.5 text-xs",
        lg: "h-9 px-4 text-sm",
        icon: "h-8 w-8",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  type = "button",
  ...props
}: ButtonProps) {
  const Comp = asChild ? Slot.Root : "button";
  return (
    <Comp
      data-slot="button"
      type={asChild ? undefined : type}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}

export { buttonVariants };
