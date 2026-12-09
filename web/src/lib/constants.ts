import type { LucideIcon } from "lucide-react";
import {
  BarChart3,
  Activity,
  BookOpenCheck,
  Building2,
  FileSearch,
  FlaskConical,
  Globe,
  Landmark,
  LayoutDashboard,
  Lightbulb,
  Newspaper,
  ServerCog,
  ShieldCheck,
  Terminal,
} from "lucide-react";

export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export const DEFAULT_INDUSTRY_ID = "telecom";
export const DEFAULT_PERIOD_ID = "2026-Q3";
export const DEFAULT_SCOPE_GROUP = "india_operator_reported";
export const DEFAULT_SCOPE_BY_INDUSTRY: Record<string, string> = {
  telecom: "india_operator_reported",
  banking: "banking_standalone",
};

export function getDefaultScopeForIndustry(
  industryId: string | null | undefined,
): string {
  if (!industryId) return DEFAULT_SCOPE_GROUP;
  return DEFAULT_SCOPE_BY_INDUSTRY[industryId.toLowerCase()] ?? DEFAULT_SCOPE_GROUP;
}

export const COMPANY_COLORS: Record<string, string> = {
  jio: "#1D4ED8",
  airtel: "#DC2626",
  vi: "#D97706",
  hdfc: "#0F4C81",
  icici: "#C2410C",
  axis: "#7C2D12",
  industry_regulator: "#0D9488",
  sector_top3: "#0F766E",
  uncovered: "#94A3B8",
};

export const COMPANY_DISPLAY_NAMES: Record<string, string> = {
  jio: "Reliance Jio",
  airtel: "Bharti Airtel",
  vi: "Vodafone Idea",
  hdfc: "HDFC Bank",
  icici: "ICICI Bank",
  axis: "Axis Bank",
  industry_regulator: "Regulator (TRAI / RBI)",
  sector_top3: "Covered Top-3 Peers",
  uncovered: "Uncovered / Rest of Market",
};

export const COMPANY_SHORT_NAMES: Record<string, string> = {
  jio: "Jio",
  airtel: "Airtel",
  vi: "Vi",
  hdfc: "HDFC",
  icici: "ICICI",
  axis: "Axis",
  industry_regulator: "Regulator",
  sector_top3: "Top-3",
  uncovered: "Rest",
};

export function getCompanyColor(companyId: string | null | undefined): string {
  if (!companyId) return COMPANY_COLORS.uncovered ?? "#94A3B8";
  return COMPANY_COLORS[companyId.toLowerCase()] ?? "#475569";
}

export function getCompanyName(
  companyId: string | null | undefined,
  fallback?: string,
): string {
  if (!companyId) return fallback ?? "—";
  return COMPANY_DISPLAY_NAMES[companyId.toLowerCase()] ?? fallback ?? companyId;
}

export function getCompanyShortName(
  companyId: string | null | undefined,
  fallback?: string,
): string {
  if (!companyId) return fallback ?? "—";
  return COMPANY_SHORT_NAMES[companyId.toLowerCase()] ?? fallback ?? companyId;
}

export interface ScopeGroupMeta {
  id: string;
  label: string;
  shortLabel: string;
  description: string;
  peerComparable: boolean;
}

export const SCOPE_GROUP_METADATA: Record<string, ScopeGroupMeta> = {
  india_operator_reported: {
    id: "india_operator_reported",
    label: "India Operator Reported (Ind AS 116)",
    shortLabel: "India Reported",
    description:
      "Company-reported Indian telecom operations under Ind AS 116 (Airtel India Mobile, Vi Consolidated India, Reliance Jio RJIL).",
    peerComparable: true,
  },
  jpl_digital_consolidated: {
    id: "jpl_digital_consolidated",
    label: "JPL Digital Consolidated",
    shortLabel: "JPL Consolidated",
    description:
      "Jio Platforms Limited consolidated digital services (RJIL connectivity plus digital platforms). Not peer-comparable with India-only mobile perimeters.",
    peerComparable: false,
  },
  airtel_consolidated_group: {
    id: "airtel_consolidated_group",
    label: "Airtel Global Consolidated Group",
    shortLabel: "Airtel Consolidated",
    description:
      "Bharti Airtel global consolidated perimeter including India, Africa, DTH, Enterprise, and Indus Towers. Isolated from India-only peers.",
    peerComparable: false,
  },
  pre_indas116_cash: {
    id: "pre_indas116_cash",
    label: "Pre-Ind AS 116 Cash EBITDA",
    shortLabel: "Pre-Ind AS 116 Cash",
    description:
      "Cash EBITDA and Cash EBITDA Margin excluding Ind AS 116 lease capitalization adjustments (Vodafone Idea cash reconciliation).",
    peerComparable: false,
  },
  trai_regulatory_wireless: {
    id: "trai_regulatory_wireless",
    label: "TRAI Regulatory Wireless",
    shortLabel: "TRAI Wireless",
    description:
      "Telecom Regulatory Authority of India (TRAI) standardized wireless subscriber counts and market shares across operators.",
    peerComparable: true,
  },
  trai_regulatory_mobile: {
    id: "trai_regulatory_mobile",
    label: "TRAI National Mobile Only",
    shortLabel: "TRAI Mobile Only",
    description: "TRAI national mobile subscriptions and market shares, excluding fixed wireless access.",
    peerComparable: true,
  },
  trai_regulatory_rural_wireless: {
    id: "trai_regulatory_rural_wireless",
    label: "TRAI Rural Wireless",
    shortLabel: "TRAI Rural Wireless",
    description: "TRAI rural wireless subscriptions include mobile and fixed wireless access.",
    peerComparable: true,
  },
  banking_standalone: {
    id: "banking_standalone",
    label: "Banking Standalone (India Bank-Level)",
    shortLabel: "Standalone",
    description:
      "RBI / SEBI Reg 33 standalone bank-level disclosures across HDFC Bank, ICICI Bank, and Axis Bank. Primary peer-comparable perimeter.",
    peerComparable: true,
  },
  banking_consolidated: {
    id: "banking_consolidated",
    label: "Banking Consolidated (Group incl. Subsidiaries)",
    shortLabel: "Consolidated",
    description:
      "Group consolidated banking financials including NBFC, AMC, and insurance subsidiaries. Never mixed with standalone bank figures.",
    peerComparable: false,
  },
  hdfc_non_annualised_roa: {
    id: "hdfc_non_annualised_roa",
    label: "HDFC Non-Annualised Quarterly ROA (Quarantined)",
    shortLabel: "Non-Annualised ROA",
    description:
      "HDFC Bank SEBI Reg 33 XBRL reports quarterly unannualised Return on Assets (~0.45%-0.49%); strictly quarantined from annualised ICICI & Axis ROA (~1.3%-2.5%).",
    peerComparable: false,
  },
  rbi_macro_system: {
    id: "rbi_macro_system",
    label: "RBI Scheduled Commercial Banks (Macro System)",
    shortLabel: "RBI SCB System",
    description:
      "All-India Scheduled Commercial Bank aggregate deposits and credit from RBI Weekly Statistical Supplement Table 4.",
    peerComparable: false,
  },
};

export function getScopeGroupLabel(scopeGroup: string | null | undefined): string {
  if (!scopeGroup) return "—";
  return SCOPE_GROUP_METADATA[scopeGroup]?.label ?? scopeGroup;
}

export function getScopeGroupShortLabel(
  scopeGroup: string | null | undefined,
): string {
  if (!scopeGroup) return "—";
  return SCOPE_GROUP_METADATA[scopeGroup]?.shortLabel ?? scopeGroup;
}

export interface StatusStyle {
  label: string;
  badgeClass: string;
  dotClass: string;
}

export const VALIDATION_STATUS_STYLES: Record<string, StatusStyle> = {
  valid: {
    label: "Valid",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-800",
    dotClass: "bg-emerald-600",
  },
  quarantined: {
    label: "Quarantined",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    dotClass: "bg-amber-600",
  },
  missing: {
    label: "Missing / N/A",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-700",
    dotClass: "bg-slate-500",
  },
  pending: {
    label: "Pending Review",
    badgeClass: "border-blue-200 bg-blue-50 text-blue-800",
    dotClass: "bg-blue-600",
  },
};

export const COVERAGE_STATUS_STYLES: Record<string, StatusStyle> = {
  valid: {
    label: "Valid",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-800",
    dotClass: "bg-emerald-600",
  },
  quarantined: {
    label: "Quarantined",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    dotClass: "bg-amber-600",
  },
  missing_not_applicable: {
    label: "Not Applicable",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-600",
    dotClass: "bg-slate-400",
  },
  missing_unknown_not_disclosed: {
    label: "Not Disclosed",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-800",
    dotClass: "bg-rose-600",
  },
  unrecorded_gap: {
    label: "Unrecorded Gap",
    badgeClass: "border-slate-300 bg-slate-50 text-slate-700",
    dotClass: "bg-slate-500",
  },
};

export const SEVERITY_STYLES: Record<string, StatusStyle> = {
  INFO: {
    label: "Info",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-700",
    dotClass: "bg-slate-500",
  },
  WARNING: {
    label: "Warning",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    dotClass: "bg-amber-600",
  },
  ERROR: {
    label: "Error",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-800",
    dotClass: "bg-rose-600",
  },
};

export interface NavItem {
  href: string;
  label: string;
  shortLabel: string;
  description: string;
  icon: LucideIcon;
}

export const NAV_ITEMS: NavItem[] = [
  {
    href: "/markets",
    label: "Market Watch",
    shortLabel: "Market Watch",
    description: "Local NSE market data",
    icon: Activity,
  },
  {
    href: "/corporate",
    label: "Corporate Intelligence",
    shortLabel: "Corporate",
    description: "Disclosures, actions, earnings calendar & event reactions",
    icon: Newspaper,
  },
  {
    href: "/macro",
    label: "Macro & RBI Policy",
    shortLabel: "Macro & RBI",
    description: "Official FX, RBI policy corridor, liquidity, G-Sec yields & reserves",
    icon: Globe,
  },
  {
    href: "/regulatory",
    label: "Banking & TRAI",
    shortLabel: "Regulatory",
    description: "SCB banking system, sectoral credit, TRAI telecom & doc search",
    icon: Landmark,
  },
  {
    href: "/",
    label: "Market Overview",
    shortLabel: "Overview",
    description: "Sector KPIs, market structure & headline insights",
    icon: LayoutDashboard,
  },
  {
    href: "/benchmarking",
    label: "Competitive Benchmarking",
    shortLabel: "Benchmarking",
    description: "Scope-isolated peer rankings & head-to-head comparisons",
    icon: BarChart3,
  },
  {
    href: "/companies",
    label: "Company Deep-Dive",
    shortLabel: "Companies",
    description: "Trends, industry pillars & accounting perimeters",
    icon: Building2,
  },
  {
    href: "/intelligence",
    label: "Intelligence Feed",
    shortLabel: "Intelligence",
    description: "Deterministic non-causal findings & methodology",
    icon: Lightbulb,
  },
  {
    href: "/evidence",
    label: "Evidence Explorer",
    shortLabel: "Evidence",
    description: "Audited observations, PDF snippets & source checksums",
    icon: FileSearch,
  },
  {
    href: "/integrity",
    label: "Data Integrity",
    shortLabel: "Integrity",
    description: "Coverage gap matrix, quarantine & validation audit",
    icon: ShieldCheck,
  },
  {
    href: "/operations",
    label: "Data Operations",
    shortLabel: "Operations",
    description: "Provider health, freshness, jobs, dataset versions & review queue",
    icon: ServerCog,
  },
  {
    href: "/analyst",
    label: "AI Analyst",
    shortLabel: "Analyst",
    description: "Hybrid Text-to-SQL & verified research tools",
    icon: Terminal,
  },
  {
    href: "/evaluation-lab",
    label: "Evaluation Lab",
    shortLabel: "Eval Lab",
    description: "Phase 7 AI benchmarks, ablations & failure analysis",
    icon: FlaskConical,
  },
  {
    href: "/reports",
    label: "Research Studio",
    shortLabel: "Reports",
    description: "Automated quarterly briefings, verification & exports",
    icon: BookOpenCheck,
  },
];
