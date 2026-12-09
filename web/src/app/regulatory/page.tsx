"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Building2,
  Landmark,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";
import {
  BankingSystemTrendChart,
  SectoralMixBarChart,
  TraiOperatorShareChart,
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
import { Input } from "@/components/ui/input";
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
  type BankingSystemResponse,
  type RegulatoryOverviewResponse,
  type SectoralCreditResponse,
  type TelecomRegulatoryResponse,
  fetchBankingSystem,
  fetchRegulatoryOverview,
  fetchRegulatoryReportsList,
  fetchSectoralCredit,
  fetchTelecomRegulatory,
  generateRegulatoryReportApi,
  searchRegulatoryDocs,
  triggerLocalRegulatorySync,
} from "@/lib/regulatory";

export default function RegulatoryIntelligencePage() {
  const isLocalLoopback = useLocalMarketBrowser();
  const [activeTab, setActiveTab] = useState("banking");
  const [overview, setOverview] = useState<RegulatoryOverviewResponse | null>(null);
  const [banking, setBanking] = useState<BankingSystemResponse | null>(null);
  const [sectoral, setSectoral] = useState<SectoralCreditResponse | null>(null);
  const [telecom, setTelecom] = useState<TelecomRegulatoryResponse | null>(null);
  const [docQuery, setDocQuery] = useState("");
  const [docResults, setDocResults] = useState<Awaited<ReturnType<typeof searchRegulatoryDocs>> | null>(null);
  const [reportsList, setReportsList] = useState<Array<{ report_type: string; title: string; description: string }>>([]);
  const [selectedReport, setSelectedReport] = useState("trai_monthly_telecom_regulatory_report");
  const [reportMd, setReportMd] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, bnk, sec, tel, reps] = await Promise.all([
        fetchRegulatoryOverview(),
        fetchBankingSystem(),
        fetchSectoralCredit(),
        fetchTelecomRegulatory(),
        fetchRegulatoryReportsList(),
      ]);
      setOverview(ov);
      setBanking(bnk);
      setSectoral(sec);
      setTelecom(tel);
      setReportsList(reps.reports);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load regulatory datasets");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSearchDocs = async () => {
    if (docQuery.trim().length < 2) return;
    try {
      const res = await searchRegulatoryDocs(docQuery.trim());
      setDocResults(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Document search failed");
    }
  };

  const handleGenerateReport = async () => {
    try {
      const res = await generateRegulatoryReportApi(selectedReport);
      setReportMd(res.markdown);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Report generation failed");
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    try {
      await triggerLocalRegulatorySync({
        categories: ["banking_system", "sectoral_credit", "telecom_regulatory"],
        mode: "incremental",
      });
      await loadAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Local sync failed");
    } finally {
      setSyncing(false);
    }
  };

  const scbAggDep = banking?.latest?.scb_aggregate_deposits;
  const scbBankCred = banking?.latest?.scb_bank_credit;
  const traiWireless = telecom?.national?.trai_wireless_subs;
  const traiVlrPct = telecom?.national?.trai_active_vlr_pct;

  return (
    <div className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-medium tracking-wider text-slate-500 uppercase">
            <Landmark className="h-3.5 w-3.5" />
            Banking System, Sectoral Credit &amp; TRAI Telecom
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">
            Regulatory Sector &amp; Document Intelligence
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            Scheduled Commercial Bank aggregates, hierarchical sectoral deployment of credit, monthly TRAI subscriber
            intelligence with explicit FWA &amp; M2M methodology boundaries, and isolated regulatory RAG evidence.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadAll()} disabled={loading}>
            <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          {isLocalLoopback && (
            <Button size="sm" onClick={() => void handleSync()} disabled={syncing}>
              {syncing ? "Syncing…" : "Sync Banking & TRAI"}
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

      {/* Headline KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>SCB Aggregate Deposits</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {scbAggDep?.value != null ? `₹${(scbAggDep.value / 1e5).toFixed(2)} L Cr` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {scbAggDep ? `${scbAggDep.date} · YoY ${scbAggDep.yoy_growth_pct ?? "—"}%` : "WSS 4T / HBS 167"}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>SCB Total Bank Credit (CD {banking?.latest?.scb_cd_ratio?.value ?? "—"}%)</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {scbBankCred?.value != null ? `₹${(scbBankCred.value / 1e5).toFixed(2)} L Cr` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {scbBankCred ? `${scbBankCred.date} · YoY ${scbBankCred.yoy_growth_pct ?? "—"}%` : "WSS 4T / HBS 167"}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>TRAI Wireless Subscribers (Incl. FWA)</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {traiWireless?.value != null ? `${traiWireless.value.toFixed(2)} M` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            {traiWireless ? `${traiWireless.period_id} · Mobile-Only: ${telecom?.national?.trai_mobile_only_subs?.value ?? "—"}M` : "TRAI Monthly PR"}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription>TRAI Active VLR &amp; Market HHI</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {traiVlrPct?.value != null ? `${traiVlrPct.value.toFixed(2)}%` : "—"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-slate-600">
            Full-market HHI: {telecom?.market_concentration?.hhi_index ?? "—"} · Reg Docs: {overview?.coverage?.counts?.documents ?? 0}
          </CardContent>
        </Card>
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-4">
        <TabsList className="grid w-full grid-cols-5">
          <TabsTrigger value="banking">Banking &amp; Sectoral</TabsTrigger>
          <TabsTrigger value="telecom">TRAI Telecom</TabsTrigger>
          <TabsTrigger value="documents">Regulatory Search</TabsTrigger>
          <TabsTrigger value="freshness">Freshness &amp; Providers</TabsTrigger>
          <TabsTrigger value="reports">Reports</TabsTrigger>
        </TabsList>

        <TabsContent value="banking" className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Building2 className="h-4 w-4" />
                  SCB Aggregate Deposits vs Bank Credit
                </CardTitle>
                <CardDescription>Scheduled Commercial Banks (Form-A WSS &amp; HBS Table 167)</CardDescription>
              </CardHeader>
              <CardContent>
                <BankingSystemTrendChart
                  deposits={banking?.histories?.scb_aggregate_deposits ?? []}
                  credit={banking?.histories?.scb_bank_credit ?? []}
                />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Broad Non-Food Credit Allocation (L1)</CardTitle>
                <CardDescription>{sectoral?.hierarchy_warning}</CardDescription>
              </CardHeader>
              <CardContent>
                <SectoralMixBarChart categories={sectoral?.categories ?? []} />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>HDFC Bank, ICICI Bank &amp; Axis Bank vs SCB System</CardTitle>
              <CardDescription>{banking?.covered_3bank_summary?.accounting_compatibility_note}</CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto text-xs">
              <table className="w-full text-left">
                <thead className="border-b text-slate-500">
                  <tr>
                    <th className="py-1.5">Bank</th>
                    <th className="py-1.5">Period</th>
                    <th className="py-1.5 text-right">Standalone Deposits (INR Cr)</th>
                    <th className="py-1.5 text-right">Approx. % SCB Deposits</th>
                    <th className="py-1.5 text-right">Standalone Advances (INR Cr)</th>
                    <th className="py-1.5 text-right">Standalone CD Ratio</th>
                  </tr>
                </thead>
                <tbody>
                  {(banking?.covered_banks_vs_system ?? []).map((b) => (
                    <tr key={b.company_id} className="border-b last:border-0">
                      <td className="py-1.5 font-semibold">{b.company_id.toUpperCase()}</td>
                      <td className="py-1.5">{b.period_id ?? "—"}</td>
                      <td className="py-1.5 text-right tabular-nums">{b.standalone_deposits_cr?.toLocaleString() ?? "—"}</td>
                      <td className="py-1.5 text-right tabular-nums">{b.approx_share_of_scb_deposits_pct ?? "—"}%</td>
                      <td className="py-1.5 text-right tabular-nums">{b.standalone_advances_cr?.toLocaleString() ?? "—"}</td>
                      <td className="py-1.5 text-right tabular-nums">{b.standalone_cd_ratio_pct ?? "—"}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Hierarchical Sectoral Deployment of Bank Credit ({sectoral?.as_of_date ?? "—"})</CardTitle>
            </CardHeader>
            <CardContent className="max-h-80 overflow-y-auto text-xs">
              <table className="w-full text-left">
                <thead className="border-b text-slate-500">
                  <tr>
                    <th className="py-1">Level</th>
                    <th className="py-1">Sector Category</th>
                    <th className="py-1 text-right">Outstanding (INR Cr)</th>
                    <th className="py-1 text-right">% of Non-Food Credit</th>
                    <th className="py-1 text-right">YoY %</th>
                  </tr>
                </thead>
                <tbody>
                  {(sectoral?.categories ?? []).map((c) => (
                    <tr key={c.series_id} className="border-b last:border-0">
                      <td className="py-1 text-slate-500">L{c.hierarchy_level}</td>
                      <td className={`py-1 ${c.hierarchy_level <= 1 ? "font-semibold" : "pl-4 text-slate-700"}`}>
                        {c.display_name}
                      </td>
                      <td className="py-1 text-right tabular-nums">{c.value_cr.toLocaleString()}</td>
                      <td className="py-1 text-right tabular-nums">{c.share_of_non_food_credit_pct ?? "—"}%</td>
                      <td className="py-1 text-right tabular-nums">{c.yoy_growth_pct ?? "—"}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="telecom" className="space-y-4">
          {telecom?.methodology_breaks?.map((mb) => (
            <Card key={mb.effective_period} className="border-amber-200 bg-amber-50/70">
              <CardContent className="py-2.5 text-xs text-amber-950">
                <strong>Methodology Break ({mb.effective_period}) — {mb.title}:</strong> {mb.detail}
              </CardContent>
            </Card>
          ))}

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Radio className="h-4 w-4" />
                TRAI Operator Wireless Market Share (%) — Full-Market Denominator
              </CardTitle>
              <CardDescription>{telecom?.market_concentration?.note}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {telecom?.operator_share_history && (
                <TraiOperatorShareChart shareHistory={telecom.operator_share_history} />
              )}

              <div className="overflow-x-auto text-xs">
                <table className="w-full text-left">
                  <thead className="border-b text-slate-500">
                    <tr>
                      <th className="py-1.5">Operator</th>
                      <th className="py-1.5">Period</th>
                      <th className="py-1.5 text-right">Wireless Mobile (M)</th>
                      <th className="py-1.5 text-right">MoM Net Add (M)</th>
                      <th className="py-1.5 text-right">Share (%)</th>
                      <th className="py-1.5 text-right">Active VLR (%)</th>
                      <th className="py-1.5">Revision Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(telecom?.operators ?? []).map((op) => (
                      <tr key={op.operator_id} className="border-b last:border-0">
                        <td className="py-1.5 font-semibold">{op.operator_id.toUpperCase()}</td>
                        <td className="py-1.5">{op.period_id}</td>
                        <td className="py-1.5 text-right tabular-nums">{op.wireless_mobile_subs_mn?.toFixed(2) ?? "—"}</td>
                        <td className="py-1.5 text-right tabular-nums">{op.mom_net_add_mn?.toFixed(2) ?? "—"}</td>
                        <td className="py-1.5 text-right tabular-nums">{op.market_share_pct?.toFixed(2) ?? "—"}%</td>
                        <td className="py-1.5 text-right tabular-nums">{op.active_vlr_pct?.toFixed(2) ?? "—"}%</td>
                        <td className="py-1.5">
                          <Badge variant={op.revision_status === "methodology_break" ? "destructive" : "secondary"}>
                            {op.revision_status}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs text-slate-500">{telecom?.scope_guardrail}</p>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="documents" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Search className="h-4 w-4" />
                Isolated Regulatory Document Search (RBI MPC &amp; TRAI BM25)
              </CardTitle>
              <CardDescription>Untrusted primary source excerpts retrieved cleanly with provenance.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex gap-2">
                <Input
                  placeholder="Search e.g. 'MPC repo rate liquidity' or '5G FWA telecom subscription M2M'..."
                  value={docQuery}
                  onChange={(e) => setDocQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void handleSearchDocs();
                  }}
                />
                <Button onClick={() => void handleSearchDocs()}>Search</Button>
              </div>
              {docResults && (
                <div className="space-y-2.5 text-xs">
                  <div className="text-slate-500">
                    Mode: {docResults.mode} · Indexed regulatory chunks: {docResults.total_indexed_chunks ?? 0} · Hits: {docResults.hits.length}
                  </div>
                  {docResults.hits.map((h) => (
                    <div key={h.chunk_id} className="rounded-md border p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-slate-900">
                        <span>{h.title}</span>
                        <Badge variant="outline">
                          {h.institution} · {h.period_id} {h.page_number ? `· p.${h.page_number}` : ""}
                        </Badge>
                      </div>
                      <p className="mt-1.5 text-slate-700">{h.excerpt}</p>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="freshness" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4" />
                Cadence-Aware Dataset Freshness &amp; Official Provider Health
              </CardTitle>
              <CardDescription>
                Publication cadences vary by dataset (daily FX vs monthly TRAI PRs vs fortnightly WSS); monthly reports are not flagged stale at 7 days.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              <table className="w-full text-left">
                <thead className="border-b text-slate-500">
                  <tr>
                    <th className="py-1.5">Dataset</th>
                    <th className="py-1.5">Cadence</th>
                    <th className="py-1.5">Latest Observation</th>
                    <th className="py-1.5 text-right">Obs</th>
                    <th className="py-1.5">Freshness State</th>
                  </tr>
                </thead>
                <tbody>
                  {(overview?.freshness ?? []).map((f) => (
                    <tr key={f.category} className="border-b last:border-0">
                      <td className="py-1.5 font-medium">{f.display_name}</td>
                      <td className="py-1.5">{f.expected_publication_frequency}</td>
                      <td className="py-1.5">{f.latest_observation_date ?? "—"}</td>
                      <td className="py-1.5 text-right tabular-nums">{f.observation_count.toLocaleString()}</td>
                      <td className="py-1.5">
                        <Badge variant={f.freshness_state === "recently_updated" ? "default" : "secondary"}>
                          {f.freshness_state}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <div className="space-y-2 pt-2">
                <h3 className="font-semibold text-slate-900">Official Provider Capabilities &amp; Limitations</h3>
                {(overview?.provider_health ?? []).map((p) => (
                  <div key={p.provider_id} className="rounded border p-2.5">
                    <div className="flex items-center justify-between font-medium">
                      <span>{p.display_name} ({p.provider_id})</span>
                      <Badge variant="outline">{p.status}</Badge>
                    </div>
                    {p.limitations && <div className="mt-1 text-slate-600">{p.limitations}</div>}
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="reports" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <BookOpen className="h-4 w-4" />
                Deterministic Part 3 Regulatory Briefings
              </CardTitle>
              <CardDescription>Zero-LLM Markdown reports generated directly from DuckDB &amp; validated metrics.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Select value={selectedReport} onValueChange={setSelectedReport}>
                  <SelectTrigger className="w-[380px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {reportsList.map((r) => (
                      <SelectItem key={r.report_type} value={r.report_type}>
                        {r.title}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button onClick={() => void handleGenerateReport()}>Generate Briefing</Button>
              </div>
              {reportMd && (
                <pre className="max-h-[520px] overflow-auto rounded-md border bg-slate-50 p-4 text-xs whitespace-pre-wrap text-slate-800">
                  {reportMd}
                </pre>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
