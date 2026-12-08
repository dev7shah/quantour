import type { ProviderQuoteRecord } from "@/lib/localMarket";

export function formatMarketNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function formatCompactNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const abs = Math.abs(value);
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(1)}K`;
  return value.toLocaleString("en-US");
}

export function extractQuoteChangePct(quote: ProviderQuoteRecord | null | undefined): number | null {
  if (!quote) return null;
  if (quote.change_pct !== null && quote.change_pct !== undefined) return quote.change_pct;
  if (quote.calculated_change_pct !== null && quote.calculated_change_pct !== undefined) {
    return quote.calculated_change_pct;
  }
  return null;
}

export function formatSignedPct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

export function formatFreshnessLabel(state: string | null | undefined): string {
  const labels: Record<string, string> = {
    streaming: "Streaming tick",
    recently_updated: "Recently updated",
    delayed: "Delayed (~15m)",
    cached: "Cached",
    historical: "Historical close",
    market_closed: "Market closed",
    unavailable: "Unavailable",
  };
  return labels[state ?? "unavailable"] ?? (state ?? "Unavailable");
}

export function freshnessBadgeTone(state: string | null | undefined): string {
  switch (state) {
    case "streaming":
      return "border-emerald-200 bg-emerald-50 text-emerald-700";
    case "recently_updated":
      return "border-blue-200 bg-blue-50 text-blue-700";
    case "delayed":
    case "cached":
      return "border-amber-200 bg-amber-50 text-amber-800";
    case "market_closed":
    case "historical":
      return "border-slate-200 bg-slate-100 text-slate-700";
    default:
      return "border-rose-200 bg-rose-50 text-rose-700";
  }
}

export function formatExchangeTimestamp(iso: string | null | undefined, tz?: string): string {
  if (!iso) return "—";
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString("en-IN", {
      timeZone: tz || "Asia/Kolkata",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return iso;
  }
}
