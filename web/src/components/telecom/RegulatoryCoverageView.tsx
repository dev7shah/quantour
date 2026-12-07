"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  buildTimeSeriesFromGrowth,
  TimeSeriesChart,
} from "@/components/charts/TimeSeriesChart";
import { DiagnosticsPanel } from "@/components/common/DiagnosticsPanel";
import {
  InspectPeerButton,
  MetricSelect,
  OverviewHeader,
} from "@/components/common/MarketOverview";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { useEvidenceDrawer } from "@/components/evidence/context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { usePeriods, useTimeseries } from "@/lib/api/queries";
import { getCompanyColor, getCompanyName, SCOPE_GROUP_METADATA } from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";
import { formatMetricValue, formatPeriodShort } from "@/lib/format";

const REGULATORY_VIEWS = [
  { scope: "trai_regulatory_wireless", label: "National wireless" },
  { scope: "trai_regulatory_mobile", label: "Mobile only" },
  { scope: "trai_regulatory_rural_wireless", label: "Rural wireless" },
] as const;

const METRICS = [
  { id: "subscribers", label: "Subscribers", unit: "MILLION_SUBSCRIBERS" },
  { id: "market_share", label: "Market share", unit: "PERCENT" },
  { id: "rural_wireless_mix", label: "Rural share of operator subscribers", unit: "PERCENT" },
] as const;

export function RegulatoryScopeLinks({ current }: { current?: string }) {
  const { buildHref } = useGlobalFilters();
  return (
    <nav aria-label="TRAI coverage views" className="flex flex-wrap items-center gap-2">
      {REGULATORY_VIEWS.map(({ scope, label }) => (
        <Button asChild size="sm" variant={scope === current ? "secondary" : "outline"} key={scope}>
          <Link href={buildHref("/", { scope })} aria-current={scope === current ? "page" : undefined}>
            {label}
          </Link>
        </Button>
      ))}
    </nav>
  );
}

export function RegulatoryCoverageView({ scopeGroup }: { scopeGroup: string }) {
  const { periodId, buildHref } = useGlobalFilters();
  const { openEvidence } = useEvidenceDrawer();
  const [metric, setMetric] = useState<(typeof METRICS)[number]["id"]>("subscribers");
  const rural = scopeGroup === "trai_regulatory_rural_wireless";
  const options = rural ? METRICS : METRICS.slice(0, 2);
  const active = options.find(({ id }) => id === metric) ?? METRICS[0];
  const scope = SCOPE_GROUP_METADATA[scopeGroup]!;
  const periods = usePeriods("telecom");
  const history = useTimeseries({
    industry_id: "telecom",
    scope_group: scopeGroup,
    metric_id: active.id,
  });
  const rows = useMemo(
    () => (history.data?.growth_series ?? []).filter((row) => row.period <= periodId),
    [history.data, periodId],
  );
  const series = useMemo(() => buildTimeSeriesFromGrowth(rows), [rows]);
  const calendar = (periods.data?.items ?? []).filter(({ period_id }) => period_id <= periodId);
  const selected = rows.filter((row) => row.period === periodId && row.value != null);
  const description = active.id === "rural_wireless_mix"
    ? "Rural subscribers as a share of each operator’s own national wireless base."
    : active.id === "market_share"
      ? rural
        ? "Each operator’s share of the full rural wireless market."
        : "Each operator’s share of the full national mobile-only market."
      : scope.description;

  function inspect(companyId: string, period: string, reportingScope?: string) {
    openEvidence({
      kind: "slice",
      title: `${getCompanyName(companyId)} · ${active.label} (${period})`,
      companyId,
      periodId: period,
      reportingScope,
      scopeGroup,
      metricId: active.id,
    });
  }

  return (
    <div className="space-y-4">
      <OverviewHeader
        title={scope.label}
        summary={scope.description}
        period={formatPeriodShort(periodId)}
        scope="Telecom Regulatory Authority of India"
        analystHref={buildHref("/analyst")}
      />
      <RegulatoryScopeLinks current={scopeGroup} />
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
          <div>
            <CardTitle>{active.label}</CardTitle>
            <CardDescription>{description}</CardDescription>
          </div>
          <MetricSelect label="TRAI metric" value={active.id} options={options} onChange={setMetric} />
        </CardHeader>
        <CardContent className="space-y-4">
          {history.isLoading ? <LoadingBlock rows={4} /> : history.isError ? (
            <StateBanner
              variant="error"
              title="Unable to load the TRAI series"
              message={history.error.message}
              actionLabel="Retry"
              onAction={() => history.refetch()}
            />
          ) : series.length === 0 ? (
            <StateBanner
              variant="empty"
              title="No reported values in this scope"
              message="Choose a different quarter or TRAI series."
            />
          ) : (
            <>
              <TimeSeriesChart
                calendar={calendar}
                series={series}
                unit={history.data?.unit ?? active.unit}
                height={310}
                ariaLabel={`${active.label} · ${scope.shortLabel}`}
                onPointClick={(point) => {
                  if (point.companyId) inspect(point.companyId, point.period, point.reportingScope);
                }}
              />
              {selected.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <caption className="sr-only">{active.label} in {formatPeriodShort(periodId)}</caption>
                    <thead className="border-y text-xs text-slate-600">
                      <tr>
                        <th scope="col" className="px-3 py-2 text-left font-medium">Operator</th>
                        <th scope="col" className="px-3 py-2 text-right font-medium">Reported value</th>
                        <th scope="col" className="w-16 px-3 py-2 text-right font-medium">Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selected.map((row) => (
                        <tr key={row.company_id} className="border-b">
                          <th scope="row" className="px-3 py-2 text-left font-medium">
                            <span aria-hidden className="mr-2 inline-block size-2 rounded-full" style={{ background: getCompanyColor(row.company_id) }} />
                            {getCompanyName(row.company_id)}
                          </th>
                          <td className="px-3 py-2 text-right font-mono">{formatMetricValue(row.value, row.unit)}</td>
                          <td className="px-3 py-2 text-right">
                            <InspectPeerButton
                              name={getCompanyName(row.company_id)}
                              onClick={() => inspect(row.company_id, row.period, row.reporting_scope)}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              <DiagnosticsPanel diagnostics={history.data?.diagnostics} limitations={history.data?.limitations} />
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
