"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Globe, Landmark, RefreshCw, TrendingUp } from "lucide-react";
import {
  FxSeriesChart,
  LiquidityRegimeChart,
  PolicyCorridorChart,
  YieldCurveChart,
} from "@/components/regulatory/RegulatoryCharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useLocalMarketBrowser } from "@/lib/localMarket";
import {
  type FxAnalyticsResponse,
  type LiquidityAnalyticsResponse,
  type PolicyAnalyticsResponse,
  type RegulatoryOverviewResponse,
  type YieldAnalyticsResponse,
  fetchMacroContext,
  fetchMacroFx,
  fetchMacroLiquidity,
  fetchMacroPolicy,
  fetchMacroYields,
  fetchRegulatoryOverview,
  triggerLocalRegulatorySync,
} from "@/lib/regulatory";

const FX_SERIES_OPTIONS = [
  { id: "fx_usd_inr_ref", label: "USD/INR (Official FBIL/RBI)" },
  { id: "fx_eur_inr_ref", label: "EUR/INR (Official FBIL/RBI)" },
  { id: "fx_gbp_inr_ref", label: "GBP/INR (Official FBIL/RBI)" },
  { id: "fx_jpy_inr_ref", label: "JPY/INR (Normalized Per 1 JPY)" },
  { id: "fx_aed_inr_ref", label: "AED/INR (Official FBIL/RBI)" },
];

export default function MacroIntelligencePage() {
  const isLocalLoopback = useLocalMarketBrowser();
  const [activeTab, setActiveTab] = useState("fx");
  const [fxSeries, setFxSeries] = useState("fx_usd_inr_ref");
  const [overview, setOverview] = useState<RegulatoryOverviewResponse | null>(null);
  const [fxData, setFxData] = useState<FxAnalyticsResponse | null>(null);
  const [policyData, setPolicyData] = useState<PolicyAnalyticsResponse | null>(null);
  const [liqData, setLiqData] = useState<LiquidityAnalyticsResponse | null>(null);
  const [yieldData, setYieldData] = useState<YieldAnalyticsResponse | null>(null);
  const [contextData, setContextData] = useState<Awaited<ReturnType<typeof fetchMacroContext>> | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, fx, pol, liq, yld, ctx] = await Promise.all([
        fetchRegulatoryOverview(),
        fetchMacroFx(fxSeries),
        fetchMacroPolicy(),
        fetchMacroLiquidity(),
        fetchMacroYields(),
        fetchMacroContext(),
      ]);
      setOverview(ov);
      setFxData(fx);
      setPolicyData(pol);
      setLiqData(liq);
      setYieldData(yld);
      setContextData(ctx);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load macro & RBI data");
    } finally {
      setLoading(false);
    }
  }, [fxSeries]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    try {
      await triggerLocalRegulatorySync({
        categories: ["fx", "monetary_policy", "liquidity", "yields", "macro_context"],
        mode: "incremental",
      });
      await loadAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Local regulatory sync failed");
    } finally {
      setSyncing(false);
    }
  };

  const repoRate = policyData?.corridor?.repo_rate;
  const latestFx = fxData?.latest;
  const liqHeadline = liqData?.headline_liquidity;
  const y10Par = yieldData?.latest_benchmarks?.gsec_10y_par_yield_fbil;

  return (
    <div className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-medium tracking-wider text-slate-500 uppercase">
            <Globe className="h-3.5 w-3.5" />
            RBI &amp; FBIL Macroeconomic Intelligence
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">
            Official FX, Monetary Policy &amp; System Liquidity
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            Verified Reserve Bank of India (RBI), FBIL reference rates, Monetary Policy Committee (MPC) corridor,
            daily Money Market Operations, G-Sec yields, and external reserves — isolated from Yahoo indicative quotes.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadAll()} disabled={loading}>
            <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          {isLocalLoopback && (
            <Button size="sm" onClick={() => void handleSync()} disabled={syncing}>
              {syncing ? "Syncing RBI…" : "Sync Official RBI"}
            </Button>
          )}
        </div>
      </div>

      {error && (
        <Card className="border-amber-300 bg-amber-50">
          <CardContent className="flex items-center gap-2 py-3 text-sm text-amber-900">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </CardContent>
        </Card>
      )}

      {/* Headline KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{fxData?.display_name ?? "USD/INR Official Reference"}</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {latestFx?.rate != null ? `${latestFx.rate.toFixed(4)}` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {latestFx?.date ? `As of ${latestFx.date} | 1M: ${latestFx.monthly_change_pct ?? "—"}%` : "No FX data cached yet"}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>RBI Policy Repo / SDF / MSF</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {repoRate != null ? `${repoRate.toFixed(2)}%` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            Floor SDF {policyData?.corridor?.sdf_floor_rate ?? "—"}% · Ceiling MSF {policyData?.corridor?.msf_ceiling_rate ?? "—"}%
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Net Banking Liquidity (RBI Sec F)</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {liqHeadline?.latest_net_liquidity_cr != null
                ? `₹${liqHeadline.latest_net_liquidity_cr.toLocaleString()} Cr`
                : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {liqHeadline?.regime_label ?? "Run RBI liquidity sync for daily MMO"}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>10Y G-Sec Par Yield (FBIL)</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {y10Par?.value != null ? `${y10Par.value.toFixed(2)}%` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {y10Par?.date ? `As of ${y10Par.date}` : "WSS Table 5 / HBS 178"}
            {overview?.coverage?.counts?.observations_total != null &&
              ` · ${overview.coverage.counts.observations_total.toLocaleString()} reg obs`}
          </CardContent>
        </Card>
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-4">
        <TabsList className="grid w-full grid-cols-5">
          <TabsTrigger value="fx">Official FX</TabsTrigger>
          <TabsTrigger value="policy">Policy Corridor &amp; NIM</TabsTrigger>
          <TabsTrigger value="liquidity">Liquidity &amp; Overnight</TabsTrigger>
          <TabsTrigger value="yields">G-Sec Yield Curve</TabsTrigger>
          <TabsTrigger value="reserves">Reserves &amp; Macro</TabsTrigger>
        </TabsList>

        <TabsContent value="fx" className="space-y-4">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-4">
              <div>
                <CardTitle>{fxData?.display_name ?? "Official Reference Rate"}</CardTitle>
                <CardDescription>{fxData?.direction_note}</CardDescription>
              </div>
              <Select value={fxSeries} onValueChange={setFxSeries}>
                <SelectTrigger className="w-[260px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {FX_SERIES_OPTIONS.map((o) => (
                    <SelectItem key={o.id} value={o.id}>
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </CardHeader>
            <CardContent className="space-y-4">
              {fxData?.series?.length ? (
                <FxSeriesChart
                  title={fxData.display_name}
                  series={fxData.series}
                  unit={fxData.canonical_unit}
                />
              ) : (
                <div className="py-12 text-center text-sm text-slate-500">No FX observations available yet.</div>
              )}

              <div className="grid grid-cols-2 gap-3 rounded-md border bg-slate-50 p-3 text-xs sm:grid-cols-5">
                <div><span className="text-slate-500">1D Move:</span> <strong>{latestFx?.daily_change_pct ?? "—"}%</strong></div>
                <div><span className="text-slate-500">1W Move:</span> <strong>{latestFx?.weekly_change_pct ?? "—"}%</strong></div>
                <div><span className="text-slate-500">YTD Move:</span> <strong>{latestFx?.ytd_change_pct ?? "—"}%</strong></div>
                <div><span className="text-slate-500">20D Avg:</span> <strong>{latestFx?.rolling_20d_avg ?? "—"}</strong></div>
                <div><span className="text-slate-500">Ann Vol:</span> <strong>{latestFx?.annualized_volatility_pct ?? "—"}%</strong></div>
              </div>

              {fxData?.benchmark_correlation?.available && (
                <div className="rounded-md border border-blue-200 bg-blue-50/70 p-3 text-xs text-blue-900">
                  <strong>Market Context:</strong> {fxData.benchmark_correlation.benchmark} daily return correlation ={" "}
                  <strong>{fxData.benchmark_correlation.daily_return_correlation}</strong> across{" "}
                  {fxData.benchmark_correlation.overlap_sessions} sessions. {fxData.benchmark_correlation.note}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="policy" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>RBI Monetary Policy Corridor &amp; Effective Rates</CardTitle>
              <CardDescription>{policyData?.comparability_note}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {policyData?.rate_history ? (
                <PolicyCorridorChart rateHistory={policyData.rate_history} />
              ) : null}

              <div className="grid gap-4 md:grid-cols-2">
                <div className="rounded-md border p-3">
                  <h3 className="mb-2 flex items-center gap-1.5 text-sm font-semibold">
                    <Landmark className="h-4 w-4 text-slate-600" />
                    Recent MPC &amp; Rate Decisions
                  </h3>
                  <div className="max-h-64 space-y-2 overflow-y-auto text-xs">
                    {(policyData?.events ?? []).slice(0, 14).map((ev) => (
                      <div key={ev.event_id} className="flex items-start justify-between gap-2 border-b pb-1.5">
                        <div>
                          <div className="font-medium text-slate-900">{ev.title}</div>
                          <div className="text-slate-500">Effective {ev.effective_date} · {ev.event_type}</div>
                        </div>
                        {ev.change_bps != null && (
                          <Badge variant="outline">{ev.change_bps > 0 ? `+${ev.change_bps}` : ev.change_bps} bps</Badge>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                <div className="rounded-md border p-3">
                  <h3 className="mb-2 flex items-center gap-1.5 text-sm font-semibold">
                    <TrendingUp className="h-4 w-4 text-slate-600" />
                    Covered Bank Standalone NIM Context (%)
                  </h3>
                  <div className="max-h-64 overflow-y-auto text-xs">
                    <table className="w-full text-left">
                      <thead className="border-b text-slate-500">
                        <tr>
                          <th className="py-1">Bank</th>
                          <th className="py-1">Period</th>
                          <th className="py-1 text-right">NIM %</th>
                          <th className="py-1 text-right">YoY</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(policyData?.covered_bank_nims ?? []).slice(-12).reverse().map((r, i) => (
                          <tr key={`${r.company_id}-${r.period_id}-${i}`} className="border-b last:border-0">
                            <td className="py-1 font-medium">{r.company_id.toUpperCase()}</td>
                            <td className="py-1 text-slate-600">{r.period_id}</td>
                            <td className="py-1 text-right tabular-nums">{r.canonical_value.toFixed(2)}%</td>
                            <td className="py-1 text-right tabular-nums">{r.yoy_pct != null ? `${r.yoy_pct}%` : "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="liquidity" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>System Liquidity &amp; Overnight Money Market Spreads</CardTitle>
              <CardDescription>
                {liqHeadline?.sign_convention ?? "RBI MMO sign convention preserved strictly."}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {liqData?.series?.net_liquidity_outstanding?.length ? (
                <LiquidityRegimeChart rows={liqData.series.net_liquidity_outstanding} />
              ) : (
                <div className="py-12 text-center text-sm text-slate-500">No liquidity MMO observations cached.</div>
              )}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="rounded-md border p-3 text-xs">
                  <div className="text-slate-500">Call Money (WACR) vs Repo</div>
                  <div className="mt-1 text-lg font-semibold tabular-nums">
                    {liqData?.money_market_spreads?.wacr_pct ?? "—"}%
                    <span className="ml-2 text-xs font-normal text-slate-500">
                      ({liqData?.money_market_spreads?.wacr_minus_repo_bps ?? "—"} bps)
                    </span>
                  </div>
                </div>
                <div className="rounded-md border p-3 text-xs">
                  <div className="text-slate-500">Triparty Repo (TREPS) vs Repo</div>
                  <div className="mt-1 text-lg font-semibold tabular-nums">
                    {liqData?.money_market_spreads?.treps_pct ?? "—"}%
                    <span className="ml-2 text-xs font-normal text-slate-500">
                      ({liqData?.money_market_spreads?.treps_minus_repo_bps ?? "—"} bps)
                    </span>
                  </div>
                </div>
                <div className="rounded-md border p-3 text-xs">
                  <div className="text-slate-500">Durable Liquidity (RBI Sec I)</div>
                  <div className="mt-1 text-lg font-semibold tabular-nums">
                    {liqData?.durable_liquidity?.net_durable_liquidity_cr != null
                      ? `₹${liqData.durable_liquidity.net_durable_liquidity_cr.toLocaleString()} Cr`
                      : "—"}
                    <span className="ml-2 text-xs font-normal text-slate-500">
                      {liqData?.durable_liquidity?.regime_label ?? ""}
                    </span>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="yields" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>SGL Government Securities &amp; Treasury Bill Yield Curve</CardTitle>
              <CardDescription>{yieldData?.methodology_note}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {yieldData?.yield_curve_sgl?.length ? (
                <YieldCurveChart points={yieldData.yield_curve_sgl} />
              ) : null}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-xs">
                <div className="rounded border p-2.5">
                  <span className="text-slate-500">10Y FBIL Par Yield:</span>{" "}
                  <strong>{y10Par?.value ?? "—"}%</strong>
                </div>
                <div className="rounded border p-2.5">
                  <span className="text-slate-500">91D Auction Cutoff:</span>{" "}
                  <strong>{yieldData?.latest_benchmarks?.tbill_91d_auction_cutoff?.value ?? "—"}%</strong>
                </div>
                <div className="rounded border p-2.5">
                  <span className="text-slate-500">10Y – 91D Steepness:</span>{" "}
                  <strong>{yieldData?.latest_benchmarks?.spread_10y_minus_91d_bps ?? "—"} bps</strong>
                </div>
                <div className="rounded border p-2.5">
                  <span className="text-slate-500">10Y Par – Repo:</span>{" "}
                  <strong>{yieldData?.latest_benchmarks?.spread_10y_par_minus_repo_bps ?? "—"} bps</strong>
                </div>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="reserves" className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Monetary Aggregates (M0/M3) &amp; FX Reserves</CardTitle>
                <CardDescription>{contextData?.monetary_and_reserves?.note}</CardDescription>
              </CardHeader>
              <CardContent className="text-xs">
                <table className="w-full text-left">
                  <thead className="border-b text-slate-500">
                    <tr>
                      <th className="py-1.5">Series</th>
                      <th className="py-1.5">As Of</th>
                      <th className="py-1.5 text-right">Value</th>
                      <th className="py-1.5 text-right">YoY %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(contextData?.monetary_and_reserves?.latest ?? {}).map(([sid, item]) => (
                      <tr key={sid} className="border-b last:border-0">
                        <td className="py-1.5 font-medium">{sid}</td>
                        <td className="py-1.5 text-slate-600">{item.date}</td>
                        <td className="py-1.5 text-right tabular-nums">
                          {item.value.toLocaleString()} {item.unit}
                        </td>
                        <td className="py-1.5 text-right tabular-nums">
                          {item.yoy_growth_pct != null ? `${item.yoy_growth_pct}%` : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Secondary Macro Context (NSO / DPIIT / DGCI&amp;S)</CardTitle>
                <CardDescription>Official publishing institutions attributed directly.</CardDescription>
              </CardHeader>
              <CardContent className="text-xs">
                <table className="w-full text-left">
                  <thead className="border-b text-slate-500">
                    <tr>
                      <th className="py-1.5">Indicator</th>
                      <th className="py-1.5">Institution</th>
                      <th className="py-1.5">Date</th>
                      <th className="py-1.5 text-right">Value</th>
                      <th className="py-1.5 text-right">YoY %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(contextData?.macro_indicators ?? {}).map(([sid, item]) => (
                      <tr key={sid} className="border-b last:border-0">
                        <td className="py-1.5 font-medium">{sid}</td>
                        <td className="py-1.5 text-slate-600">{item.source_institution}</td>
                        <td className="py-1.5 text-slate-600">{item.date}</td>
                        <td className="py-1.5 text-right tabular-nums">{item.value.toLocaleString()}</td>
                        <td className="py-1.5 text-right tabular-nums">
                          {item.yoy_pct != null ? `${item.yoy_pct}%` : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
