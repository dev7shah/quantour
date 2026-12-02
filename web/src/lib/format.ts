export interface FormatOptions {
  fallback?: string;
}

const DEFAULT_FALLBACK = "—";

function isMissingNumber(value: number | null | undefined): value is null | undefined {
  return value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value);
}

/**
 * Format a generic finite number with grouping separators.
 * Null, undefined, NaN, and Infinity always render as "—" (never "0").
 */
export function formatNumber(
  value: number | null | undefined,
  decimals = 2,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value);
}

/**
 * Format Indian Rupee Crores (e.g., "₹35,307 Cr").
 */
export function formatInrCrore(
  value: number | null | undefined,
  decimals = 0,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return `₹${formatNumber(value, decimals)} Cr`;
}

/**
 * Format monthly ARPU in INR per user per month (e.g., "₹271").
 */
export function formatArpu(
  value: number | null | undefined,
  decimals = 0,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return `₹${formatNumber(value, decimals)}`;
}

/**
 * Format subscriber count in millions (e.g., "495.2 M").
 */
export function formatSubscribers(
  value: number | null | undefined,
  decimals = 1,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return `${formatNumber(value, decimals)} M`;
}

/**
 * Format a percentage level where input is already in percentage units (e.g., 61.0 -> "61.00%").
 */
export function formatPercent(
  value: number | null | undefined,
  decimals = 2,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return `${formatNumber(value, decimals)}%`;
}

/**
 * Format a relative percentage change with explicit sign (e.g., +10.05 -> "+10.05%").
 */
export function formatPctChange(
  value: number | null | undefined,
  decimals = 2,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  const sign = value > 0 ? "+" : "";
  return `${sign}${formatNumber(value, decimals)}%`;
}

/**
 * Format an absolute percentage-point change with explicit "pp" unit (e.g., -1.20 -> "-1.20 pp").
 */
export function formatPpChange(
  value: number | null | undefined,
  decimals = 2,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  const sign = value > 0 ? "+" : "";
  return `${sign}${formatNumber(value, decimals)} pp`;
}

/**
 * Format a basis-point change with explicit "bps" unit (e.g., -120 -> "-120 bps").
 * Expects value in basis points (or converts from percentage points if caller multiplies by 100 first).
 */
export function formatBpsChange(
  value: number | null | undefined,
  decimals = 0,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  const sign = value > 0 ? "+" : "";
  return `${sign}${formatNumber(value, decimals)} bps`;
}

/**
 * Format Herfindahl-Hirschman Index points on the 0-10,000 scale (e.g., 3,242.2).
 */
export function formatHhi(
  value: number | null | undefined,
  decimals = 1,
  options?: FormatOptions,
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  return formatNumber(value, decimals);
}

/**
 * Format a canonical metric value based on its backend unit identifier.
 */
export function formatMetricValue(
  value: number | null | undefined,
  unit: string | null | undefined,
  options?: FormatOptions & { decimals?: number },
): string {
  if (isMissingNumber(value)) return options?.fallback ?? DEFAULT_FALLBACK;
  const normalizedUnit = (unit ?? "").toUpperCase();
  switch (normalizedUnit) {
    case "INR_CRORE":
      return formatInrCrore(value, options?.decimals ?? 0, options);
    case "INR_PER_USER_MONTH":
    case "INR":
      return formatArpu(value, options?.decimals ?? 1, options);
    case "MILLION_SUBSCRIBERS":
    case "MILLIONS":
      return formatSubscribers(value, options?.decimals ?? 1, options);
    case "PERCENT":
      return formatPercent(value, options?.decimals ?? 2, options);
    case "PERCENTAGE_POINTS":
    case "PP":
      return formatPpChange(value, options?.decimals ?? 2, options);
    case "BASIS_POINTS":
    case "BPS":
      return formatBpsChange(value, options?.decimals ?? 0, options);
    case "HHI_POINTS":
      return formatHhi(value, options?.decimals ?? 1, options);
    case "INDEX_100":
      return formatNumber(value, options?.decimals ?? 1, options);
    default:
      return formatNumber(value, options?.decimals ?? 2, options);
  }
}

/**
 * Convert a canonical calendar period ID (e.g., "2026-Q3") or fiscal code ("Q2_FY27")
 * into a compact Indian fiscal-quarter label ("Q2 FY27").
 */
export function formatPeriodShort(
  periodId: string | null | undefined,
  fiscalPeriodCode?: string | null,
  options?: FormatOptions,
): string {
  if (fiscalPeriodCode && fiscalPeriodCode.trim()) {
    return fiscalPeriodCode.trim().replaceAll("_", " ");
  }
  if (!periodId || !periodId.trim()) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  const trimmed = periodId.trim();
  const match = /^(\d{4})-Q([1-4])$/.exec(trimmed);
  if (!match) return trimmed;
  const year = Number(match[1]);
  const calQuarter = Number(match[2]);
  if (!Number.isFinite(year) || !Number.isFinite(calQuarter)) return trimmed;

  // Indian telecom fiscal year begins in April:
  // Calendar Q2 (Apr-Jun) -> Q1 FY(YY+1)
  // Calendar Q3 (Jul-Sep) -> Q2 FY(YY+1)
  // Calendar Q4 (Oct-Dec) -> Q3 FY(YY+1)
  // Calendar Q1 (Jan-Mar) -> Q4 FY(YY)
  const fiscalQuarter = calQuarter === 1 ? 4 : calQuarter - 1;
  const fiscalYearEnd = calQuarter === 1 ? year : year + 1;
  const fyShort = String(fiscalYearEnd).slice(-2);
  return `Q${fiscalQuarter} FY${fyShort}`;
}

/**
 * Format an ISO date or timestamp string into a concise institutional date (e.g., "30 Sep 2026").
 */
export function formatDate(
  value: string | null | undefined,
  options?: FormatOptions,
): string {
  if (!value || !value.trim()) return options?.fallback ?? DEFAULT_FALLBACK;
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(parsed);
}

/**
 * Truncate a SHA-256 checksum for dense table/drawer display while preserving uniqueness.
 */
export function formatChecksum(
  checksum: string | null | undefined,
  head = 8,
  tail = 4,
  options?: FormatOptions,
): string {
  if (!checksum || !checksum.trim()) return options?.fallback ?? DEFAULT_FALLBACK;
  const clean = checksum.trim();
  if (clean.length <= head + tail + 1) return clean;
  return `${clean.slice(0, head)}…${clean.slice(-tail)}`;
}
