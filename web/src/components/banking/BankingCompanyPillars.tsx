"use client";

import { useMemo } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { MethodologyPopover } from "@/components/common/MethodologyPopover";
import { DataTable } from "@/components/data/DataTable";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useBankingPillar } from "@/lib/api/queries";
import { getCompanyName } from "@/lib/constants";
import {
  formatBpsChange,
  formatInrCrore,
  formatPercent,
  formatPeriodShort,
  formatPpChange,
} from "@/lib/format";
import { cn } from "@/lib/utils";

interface BankingCompanyPillarsProps {
  companyId: string;
  scopeGroup: string;
}

type ComparisonRow = Record<string, unknown>;

function numField(row: ComparisonRow, key: string): number | null {
  const val = row[key];
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

export function BankingCompanyPillars({
  companyId,
  scopeGroup,
}: BankingCompanyPillarsProps) {
  const { openEvidence } = useEvidenceDrawer();
  const isStandalone = scopeGroup === "banking_standalone";
  const effectiveScope = isStandalone ? "banking_standalone" : "banking_standalone";

  const niiNimQuery = useBankingPillar(
    "nii-nim",
    {
      industry_id: "banking",
      scope_group: effectiveScope,
      company_ids: [companyId],
    },
    { enabled: Boolean(companyId) },
  );

  const depAdvQuery = useBankingPillar(
    "deposits-advances",
    {
      industry_id: "banking",
      scope_group: effectiveScope,
      company_ids: [companyId],
    },
    { enabled: Boolean(companyId) },
  );

  const capitalQuery = useBankingPillar(
    "capital-adequacy",
    {
      industry_id: "banking",
      scope_group: effectiveScope,
      company_ids: [companyId],
    },
    { enabled: Boolean(companyId) },
  );

  const marginCols = useMemo<ColumnDef<ComparisonRow>[]>(
    () => [
      {
        accessorKey: "period",
        header: "Quarter",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-medium text-[#0F172A]">
            {formatPeriodShort(String(row.original.period ?? ""))}
          </span>
        ),
      },
      {
        id: "nii_inr_cr",
        header: "NII",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatInrCrore(numField(row.original, "nii_inr_cr"))}
          </span>
        ),
      },
      {
        id: "nii_qoq_pct",
        header: "NII QoQ",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatPctStr(numField(row.original, "nii_qoq_pct"))}
          </span>
        ),
      },
      {
        id: "nim_pct",
        header: "Reported NIM",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold text-[#0F172A] tabular-nums">
            {formatPercent(numField(row.original, "nim_pct"), 2)}
          </span>
        ),
      },
      {
        id: "nim_qoq_bps",
        header: "NIM QoQ (bps)",
        cell: ({ row }) => {
          const bps = numField(row.original, "nim_qoq_bps");
          return (
            <span
              className={cn(
                "font-mono text-xs tabular-nums",
                bps !== null && bps > 0
                  ? "text-emerald-700"
                  : bps !== null && bps < 0
                    ? "text-rose-700"
                    : "text-slate-600",
              )}
            >
              {formatBpsChange(bps)}
            </span>
          );
        },
      },
      {
        id: "nii_up_nim_down_qoq",
        header: "Margin Signal",
        cell: ({ row }) => {
          const div = Boolean(row.original.nii_up_nim_down_qoq);
          return (
            <Badge variant={div ? "warning" : "secondary"} className="text-[10px]">
              {div ? "NII ↑ / NIM ↓" : "Aligned"}
            </Badge>
          );
        },
      },
    ],
    [],
  );

  const balanceCols = useMemo<ColumnDef<ComparisonRow>[]>(
    () => [
      {
        accessorKey: "period",
        header: "Quarter",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-medium text-[#0F172A]">
            {formatPeriodShort(String(row.original.period ?? ""))}
          </span>
        ),
      },
      {
        id: "advances_inr_cr",
        header: "Net Advances (Sch. 9)",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatInrCrore(numField(row.original, "advances_inr_cr"))}
          </span>
        ),
      },
      {
        id: "deposits_inr_cr",
        header: "Deposits",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatInrCrore(numField(row.original, "deposits_inr_cr"))}
          </span>
        ),
      },
      {
        id: "cd_ratio_pct",
        header: "CD Ratio",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold tabular-nums">
            {formatPercent(numField(row.original, "cd_ratio_pct"), 2)}
          </span>
        ),
      },
      {
        id: "loan_minus_deposit_qoq_pp",
        header: "Loan−Dep QoQ Spread",
        cell: ({ row }) => {
          const pp = numField(row.original, "loan_minus_deposit_qoq_pp");
          return (
            <span
              className={cn(
                "font-mono text-xs tabular-nums",
                pp !== null && pp > 0 ? "text-amber-700" : "text-emerald-700",
              )}
            >
              {formatPpChange(pp)}
            </span>
          );
        },
      },
    ],
    [],
  );

  const capitalCols = useMemo<ColumnDef<ComparisonRow>[]>(
    () => [
      {
        accessorKey: "period",
        header: "Quarter",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-medium text-[#0F172A]">
            {formatPeriodShort(String(row.original.period ?? ""))}
          </span>
        ),
      },
      {
        id: "crar_pct",
        header: "CRAR",
        cell: ({ row }) => (
          <span className="font-mono text-xs font-semibold tabular-nums">
            {formatPercent(numField(row.original, "crar_pct"), 2)}
          </span>
        ),
      },
      {
        id: "cet1_pct",
        header: "CET1 Ratio",
        cell: ({ row }) => (
          <span className="font-mono text-xs tabular-nums">
            {formatPercent(numField(row.original, "cet1_pct"), 2)}
          </span>
        ),
      },
      {
        id: "headroom_above_11_5_crar_bps",
        header: "Headroom >11.5% CRAR",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-emerald-700 tabular-nums">
            {formatBpsChange(numField(row.original, "headroom_above_11_5_crar_bps"))}
          </span>
        ),
      },
      {
        id: "headroom_above_8_0_cet1_bps",
        header: "Headroom >8.0% CET1",
        cell: ({ row }) => (
          <span className="font-mono text-xs text-emerald-700 tabular-nums">
            {formatBpsChange(numField(row.original, "headroom_above_8_0_cet1_bps"))}
          </span>
        ),
      },
    ],
    [],
  );

  if (!isStandalone) {
    return (
      <StateBanner
        variant="warning"
        title="Standalone Banking Pillar View"
        message={`Deep-dive margin, Schedule 9 balance-sheet, and Basel III capital headroom pillars require standalone bank filings ('banking_standalone'). Currently viewing '${scopeGroup}'.`}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* NII & NIM Margin Divergence */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle>NII &amp; Net Interest Margin Spread Dynamics</CardTitle>
              <CardDescription>
                Tracks quarter-on-quarter NII volume vs. reported NIM compression/expansion
              </CardDescription>
            </div>
            <CardAction>
              <MethodologyPopover
                title={`NII & NIM (${getCompanyName(companyId)})`}
                methodology="NIM is sourced strictly from bank-reported quarterly annualised disclosures; NII is derived as Interest Earned − Interest Expended from standalone XBRL."
                scopeLabel="banking_standalone"
                sourcesCount={niiNimQuery.data?.sources?.length}
                limitations={niiNimQuery.data?.limitations}
                onInspectSources={() =>
                  openEvidence({
                    kind: "sources",
                    title: `NII & NIM Sources (${getCompanyName(companyId)})`,
                    sources: niiNimQuery.data?.sources ?? [],
                    diagnostics: niiNimQuery.data?.diagnostics,
                    limitations: niiNimQuery.data?.limitations,
                  })
                }
              />
            </CardAction>
          </CardHeader>
          <CardContent className="p-0">
            {niiNimQuery.isLoading ? (
              <div className="p-4">
                <LoadingBlock rows={3} />
              </div>
            ) : (
              <DataTable
                data={(niiNimQuery.data?.comparisons ?? []) as ComparisonRow[]}
                columns={marginCols}
                className="rounded-none border-0"
                emptyMessage="No NII/NIM comparison rows returned."
              />
            )}
          </CardContent>
        </Card>

        {/* Deposits vs Schedule 9 Advances & CD Ratio */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle>Deposits, Net Advances &amp; Credit-to-Deposit</CardTitle>
              <CardDescription>
                Monitors loan-to-deposit QoQ growth spread and balance-sheet CD% funding pressure
              </CardDescription>
            </div>
            <CardAction>
              <MethodologyPopover
                title={`Deposits & Net Advances (${getCompanyName(companyId)})`}
                formula="CD Ratio (%) = (Period-End Net Advances [Sch. 9] / Total Deposits [Sch. 3]) × 100"
                scopeLabel="banking_standalone"
                sourcesCount={depAdvQuery.data?.sources?.length}
                limitations={depAdvQuery.data?.limitations}
                onInspectSources={() =>
                  openEvidence({
                    kind: "sources",
                    title: `Deposits & Advances Sources (${getCompanyName(companyId)})`,
                    sources: depAdvQuery.data?.sources ?? [],
                    diagnostics: depAdvQuery.data?.diagnostics,
                    limitations: depAdvQuery.data?.limitations,
                  })
                }
              />
            </CardAction>
          </CardHeader>
          <CardContent className="p-0">
            {depAdvQuery.isLoading ? (
              <div className="p-4">
                <LoadingBlock rows={3} />
              </div>
            ) : (
              <DataTable
                data={(depAdvQuery.data?.comparisons ?? []) as ComparisonRow[]}
                columns={balanceCols}
                className="rounded-none border-0"
                emptyMessage="No deposits vs advances rows returned."
              />
            )}
          </CardContent>
        </Card>
      </div>

      {/* Capital Adequacy Regulatory Buffer Headroom */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2">
          <div>
            <CardTitle>Basel III Capital Adequacy &amp; Regulatory Buffer Headroom</CardTitle>
            <CardDescription>
              CRAR and CET1 buffer bps above RBI Basel III baseline minimums including CCB (11.50% CRAR / 8.00% CET1)
            </CardDescription>
          </div>
          <CardAction>
            <MethodologyPopover
              title={`Capital Adequacy (${getCompanyName(companyId)})`}
              methodology="Baseline regulatory thresholds: 11.50% Total CRAR and 8.00% CET1 including 2.50% Capital Conservation Buffer; HDFC Bank and ICICI Bank additionally carry D-SIB surcharges."
              scopeLabel="banking_standalone"
              sourcesCount={capitalQuery.data?.sources?.length}
              limitations={capitalQuery.data?.limitations}
              onInspectSources={() =>
                openEvidence({
                  kind: "sources",
                  title: `Capital Adequacy Sources (${getCompanyName(companyId)})`,
                  sources: capitalQuery.data?.sources ?? [],
                  diagnostics: capitalQuery.data?.diagnostics,
                  limitations: capitalQuery.data?.limitations,
                })
              }
            />
          </CardAction>
        </CardHeader>
        <CardContent className="p-0">
          {capitalQuery.isLoading ? (
            <div className="p-4">
              <LoadingBlock rows={3} />
            </div>
          ) : (
            <DataTable
              data={(capitalQuery.data?.comparisons ?? []) as ComparisonRow[]}
              columns={capitalCols}
              className="rounded-none border-0"
              emptyMessage="No capital headroom rows returned."
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function formatPctStr(value: number | null): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}%`;
}
