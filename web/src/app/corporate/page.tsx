"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Calendar,
  Download,
  FileText,
  Layers,
  Newspaper,
  RefreshCw,
  Search,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import {
  DividendHistoryChart,
  EventReactionChart,
} from "@/components/corporate/CorporateCharts";
import { EventDetailDrawer } from "@/components/corporate/EventDetailDrawer";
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
import {
  type CorporateActionAnalyticsResponse,
  type CorporateActionItem,
  type CorporateCalendarResponse,
  type CorporateDocumentItem,
  type CorporateDocumentSearchResponse,
  type CorporateEntitySummary,
  type CorporateEventDetailResponse,
  type CorporateEventItem,
  type CorporateMarketReactionsResponse,
  type CorporateProvidersStatusResponse,
  fetchCorporateActionAnalytics,
  fetchCorporateActions,
  fetchCorporateCalendar,
  fetchCorporateDigest,
  fetchCorporateDocuments,
  fetchCorporateEntities,
  fetchCorporateEventDetail,
  fetchCorporateEvents,
  fetchCorporateMarketReactions,
  fetchCorporateProvidersStatus,
  fetchCorporateReleases,
  fetchCorporateReportTemplates,
  generateCorporateReport,
  importLocalBseRows,
  processLocalCorporateDocuments,
  searchCorporateDocuments,
  syncLocalCorporateEntity,
} from "@/lib/corporate";
import { useLocalMarketBrowser } from "@/lib/localMarket";

type CorpTab =
  | "feed"
  | "earnings"
  | "actions"
  | "reactions"
  | "documents"
  | "coverage"
  | "reports";

const CATEGORY_OPTIONS = [
  "all",
  "financial_results",
  "earnings_release",
  "earnings_call",
  "investor_presentation",
  "annual_report",
  "board_meeting",
  "board_outcome",
  "management_change",
  "dividend",
  "stock_split",
  "bonus_issue",
  "rights_issue",
  "buyback",
  "acquisition",
  "divestiture",
  "financing",
  "credit_rating",
  "regulatory",
  "shareholding",
  "material_disclosure",
];

export default function CorporatePage() {
  const isLocal = useLocalMarketBrowser();
  const [activeTab, setActiveTab] = useState<CorpTab>("feed");
  const [selectedEntity, setSelectedEntity] = useState<string>("hdfc");
  const [feedEntityFilter, setFeedEntityFilter] = useState<string>("all");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [busy, setBusy] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Loaded data stores
  const [entities, setEntities] = useState<CorporateEntitySummary[]>([]);
  const [eventsTotal, setEventsTotal] = useState<number>(0);
  const [events, setEvents] = useState<CorporateEventItem[]>([]);
  const [selectedEventDetail, setSelectedEventDetail] =
    useState<CorporateEventDetailResponse | null>(null);

  const [calendarData, setCalendarData] = useState<CorporateCalendarResponse | null>(null);
  const [releases, setReleases] = useState<Array<Record<string, unknown>>>([]);
  const [digestData, setDigestData] = useState<Record<string, unknown> | null>(null);

  const [actionsList, setActionsList] = useState<CorporateActionItem[]>([]);
  const [actionAnalytics, setActionAnalytics] =
    useState<CorporateActionAnalyticsResponse | null>(null);

  const [reactionsData, setReactionsData] =
    useState<CorporateMarketReactionsResponse | null>(null);

  const [documentsList, setDocumentsList] = useState<CorporateDocumentItem[]>([]);
  const [docSearchQuery, setDocSearchQuery] = useState<string>(
    "Jio Platforms consolidated standalone results",
  );
  const [docSearchResult, setDocSearchResult] =
    useState<CorporateDocumentSearchResponse | null>(null);

  const [providersStatus, setProvidersStatus] =
    useState<CorporateProvidersStatusResponse | null>(null);

  // Manual BSE CSV/JSON import form state
  const [bseJsonText, setBseJsonText] = useState<string>(
    JSON.stringify(
      [
        {
          SCRIP_CD: "500180",
          SLONGNAME: "HDFC Bank Limited",
          NEWSSUB: "Analyst / Institutional Investor Meet Intimation",
          CATEGORYNAME: "Investor Presentation",
          DT_TM: "2026-12-08 17:15:00",
        },
      ],
      null,
      2,
    ),
  );
  const [bseImportStatus, setBseImportStatus] = useState<string | null>(null);

  // Reports studio state
  const [reportTemplates, setReportTemplates] = useState<
    Array<{ report_type: string; title: string; description: string; requires_entity: boolean }>
  >([]);
  const [selectedReportType, setSelectedReportType] = useState<string>(
    "corporate_earnings_digest",
  );
  const [generatedReport, setGeneratedReport] = useState<Record<string, unknown> | null>(null);

  const refreshFeedAndEntities = useCallback(async () => {
    try {
      const [entRes, evRes, provRes] = await Promise.all([
        fetchCorporateEntities(),
        fetchCorporateEvents({
          entity_id: feedEntityFilter === "all" ? undefined : feedEntityFilter,
          category: categoryFilter === "all" ? undefined : categoryFilter,
          search: searchQuery.trim() || undefined,
          limit: 60,
        }),
        fetchCorporateProvidersStatus(false),
      ]);
      setEntities(entRes.items);
      setEventsTotal(evRes.total);
      setEvents(evRes.items);
      setProvidersStatus(provRes);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed loading corporate feed.");
    }
  }, [feedEntityFilter, categoryFilter, searchQuery]);

  const refreshEntityTabs = useCallback(async () => {
    try {
      const [cal, rel, dig, actList, actAna, rx, docs] = await Promise.all([
        fetchCorporateCalendar({ entity_id: selectedEntity, limit: 40 }),
        fetchCorporateReleases({ entity_id: selectedEntity, limit: 30 }),
        fetchCorporateDigest(selectedEntity),
        fetchCorporateActions({ entity_id: selectedEntity, limit: 40 }),
        fetchCorporateActionAnalytics(selectedEntity),
        fetchCorporateMarketReactions(selectedEntity, { limit: 20 }),
        fetchCorporateDocuments({ entity_id: selectedEntity, limit: 40 }),
      ]);
      setCalendarData(cal);
      setReleases(rel.items);
      setDigestData(dig);
      setActionsList(actList.items);
      setActionAnalytics(actAna);
      setReactionsData(rx);
      setDocumentsList(docs.items);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed loading entity corporate data.");
    }
  }, [selectedEntity]);

  useEffect(() => {
    void refreshFeedAndEntities();
    void fetchCorporateReportTemplates()
      .then((res) => setReportTemplates(res.templates))
      .catch(() => {});
  }, [refreshFeedAndEntities]);

  useEffect(() => {
    void refreshEntityTabs();
  }, [refreshEntityTabs]);

  const handleOpenEvent = async (eventId: string) => {
    try {
      setBusy(`event-${eventId}`);
      const detail = await fetchCorporateEventDetail(eventId);
      setSelectedEventDetail(detail);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not load event detail.");
    } finally {
      setBusy(null);
    }
  };

  const handleDocSearch = async () => {
    if (!docSearchQuery.trim()) return;
    setBusy("search-docs");
    try {
      const res = await searchCorporateDocuments(
        docSearchQuery.trim(),
        feedEntityFilter === "all" ? undefined : feedEntityFilter,
        8,
      );
      setDocSearchResult(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Document search failed.");
    } finally {
      setBusy(null);
    }
  };

  const handleLocalSync = async () => {
    setBusy("sync");
    try {
      await syncLocalCorporateEntity({ entity_id: selectedEntity, lookback_days: 30 });
      await Promise.all([refreshFeedAndEntities(), refreshEntityTabs()]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Local sync failed.");
    } finally {
      setBusy(null);
    }
  };

  const handleProcessDocs = async () => {
    setBusy("proc-docs");
    try {
      await processLocalCorporateDocuments({ entity_id: selectedEntity, limit: 5 });
      await refreshEntityTabs();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Document processing failed.");
    } finally {
      setBusy(null);
    }
  };

  const handleBseImport = async () => {
    setBusy("bse-import");
    try {
      const parsed = JSON.parse(bseJsonText) as Array<Record<string, unknown>>;
      const res = await importLocalBseRows({
        kind: "announcements",
        default_entity_id: selectedEntity,
        rows: Array.isArray(parsed) ? parsed : [parsed],
      });
      setBseImportStatus(
        `Imported ${String(res.announcements_imported ?? 0)} BSE row(s); events reconciled: ${String(res.events_reconciled ?? 0)}.`,
      );
      await refreshFeedAndEntities();
    } catch (err) {
      setBseImportStatus(
        `Import error: ${err instanceof Error ? err.message : "Invalid JSON array"}`,
      );
    } finally {
      setBusy(null);
    }
  };

  const handleGenerateReport = async () => {
    setBusy("gen-report");
    try {
      const res = await generateCorporateReport({
        report_type: selectedReportType,
        entity_id: selectedEntity,
        limit: 25,
      });
      setGeneratedReport(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to generate report.");
    } finally {
      setBusy(null);
    }
  };

  const counts = providersStatus?.coverage?.counts ?? {};

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800/80 pb-4">
        <div>
          <div className="flex items-center gap-2 text-sky-400">
            <Newspaper className="h-5 w-5" />
            <span className="text-xs font-semibold uppercase tracking-wider">
              Part 2 · Corporate Intelligence Engine
            </span>
          </div>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-white">
            Corporate Disclosures, Earnings, Actions & Event Study
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Unified NSE announcements, Ind-AS & Banking XBRL releases, dividends/splits, issuer IR, SEC EDGAR, and Part 1 event-window reactions.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select value={selectedEntity} onValueChange={setSelectedEntity}>
            <SelectTrigger className="w-[190px] border-slate-700 bg-slate-900">
              <SelectValue placeholder="Active company" />
            </SelectTrigger>
            <SelectContent>
              {entities.map((e) => (
                <SelectItem key={e.entity_id} value={e.entity_id}>
                  {e.display_name} {e.nse_symbol ? `(${e.nse_symbol})` : ""}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {isLocal && (
            <Button
              size="sm"
              variant="outline"
              onClick={handleLocalSync}
              disabled={busy === "sync"}
              className="border-sky-500/40 text-sky-300"
            >
              <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${busy === "sync" ? "animate-spin" : ""}`} />
              Sync {selectedEntity.toUpperCase()}
            </Button>
          )}
        </div>
      </div>

      {errorMsg && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-4 py-2.5 text-sm text-rose-200">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Telemetry summary cards */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Entities</CardDescription>
            <CardTitle className="font-mono text-xl text-white">
              {counts.entities ?? entities.length}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Canonical Events</CardDescription>
            <CardTitle className="font-mono text-xl text-sky-300">
              {counts.events ?? eventsTotal}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Raw Disclosures</CardDescription>
            <CardTitle className="font-mono text-xl text-slate-200">
              {counts.announcements ?? 0}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Earnings Releases</CardDescription>
            <CardTitle className="font-mono text-xl text-emerald-300">
              {counts.earnings_releases ?? 0}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Corporate Actions</CardDescription>
            <CardTitle className="font-mono text-xl text-amber-300">
              {counts.corporate_actions ?? 0}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card className="border-slate-800 bg-slate-900/60">
          <CardHeader className="pb-1">
            <CardDescription>Indexed Docs (Corp)</CardDescription>
            <CardTitle className="font-mono text-xl text-purple-300">
              {counts.documents_indexed ?? 0} / {counts.documents_total ?? 0}
            </CardTitle>
          </CardHeader>
        </Card>
      </div>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as CorpTab)}>
        <TabsList className="flex h-auto flex-wrap gap-1 bg-slate-900/80 p-1">
          <TabsTrigger value="feed">Disclosure Feed</TabsTrigger>
          <TabsTrigger value="earnings">Earnings & Calendar</TabsTrigger>
          <TabsTrigger value="actions">Actions & Yield</TabsTrigger>
          <TabsTrigger value="reactions">Event Study</TabsTrigger>
          <TabsTrigger value="documents">Documents & RAG</TabsTrigger>
          <TabsTrigger value="coverage">Providers & BSE Import</TabsTrigger>
          <TabsTrigger value="reports">Corporate Reports</TabsTrigger>
        </TabsList>

        {/* 1. DISCLOSURE FEED */}
        <TabsContent value="feed" className="mt-4 space-y-4">
          <Card className="border-slate-800 bg-slate-900/50">
            <CardHeader>
              <CardTitle className="text-base">Canonical Events Feed ({eventsTotal})</CardTitle>
              <CardDescription>
                Deduplicated multi-provider timeline. Click any event row to inspect linked raw announcements, documents & market reaction.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Select value={feedEntityFilter} onValueChange={setFeedEntityFilter}>
                  <SelectTrigger className="w-[170px] border-slate-700 bg-slate-950">
                    <SelectValue placeholder="All entities" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All Entities</SelectItem>
                    {entities.map((e) => (
                      <SelectItem key={e.entity_id} value={e.entity_id}>
                        {e.display_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Select value={categoryFilter} onValueChange={setCategoryFilter}>
                  <SelectTrigger className="w-[190px] border-slate-700 bg-slate-950">
                    <SelectValue placeholder="All categories" />
                  </SelectTrigger>
                  <SelectContent>
                    {CATEGORY_OPTIONS.map((c) => (
                      <SelectItem key={c} value={c}>
                        {c === "all" ? "All Categories" : c}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <div className="flex flex-1 min-w-[220px] gap-2">
                  <Input
                    placeholder="Search announcements or keywords…"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void refreshFeedAndEntities();
                    }}
                    className="border-slate-700 bg-slate-950"
                  />
                  <Button variant="secondary" onClick={refreshFeedAndEntities}>
                    <Search className="h-4 w-4" />
                  </Button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3">Date</th>
                      <th className="py-2 pr-3">Entity</th>
                      <th className="py-2 pr-3">Category</th>
                      <th className="py-2 pr-3">Materiality</th>
                      <th className="py-2 pr-3">Headline</th>
                      <th className="py-2 pr-3">Sources</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {events.map((ev) => (
                      <tr
                        key={ev.event_id}
                        onClick={() => void handleOpenEvent(ev.event_id)}
                        className="cursor-pointer hover:bg-slate-800/40"
                      >
                        <td className="py-2 pr-3 font-mono text-slate-300 whitespace-nowrap">
                          {ev.event_date ?? ev.publication_timestamp_utc.slice(0, 10)}
                        </td>
                        <td className="py-2 pr-3 font-medium text-sky-300 uppercase">
                          {ev.entity_id}
                        </td>
                        <td className="py-2 pr-3">
                          <Badge variant="outline" className="border-slate-700 text-slate-200">
                            {ev.primary_category}
                          </Badge>
                        </td>
                        <td className="py-2 pr-3 text-amber-300">{ev.materiality}</td>
                        <td className="py-2 pr-3 text-slate-100">{ev.canonical_title}</td>
                        <td className="py-2 pr-3 font-mono text-slate-400">
                          {ev.source_count} ({ev.providers.join(", ")})
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* 2. EARNINGS & CALENDAR */}
        <TabsContent value="earnings" className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="border-slate-800 bg-slate-900/50">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Calendar className="h-4 w-4 text-sky-400" />
                  Earnings & Board Meeting Calendar ({calendarData?.total ?? 0})
                </CardTitle>
                <CardDescription>
                  Confirmed exchange board meeting notices vs tentative Yahoo schedule estimates.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 max-h-[360px] overflow-y-auto">
                {(calendarData?.items ?? []).slice(0, 20).map((item) => (
                  <div
                    key={item.calendar_event_id}
                    className="flex items-start justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                  >
                    <div>
                      <div className="font-medium text-slate-100">{item.title}</div>
                      <div className="mt-0.5 text-slate-400">
                        {item.announcement_source} · {item.event_type}
                        {item.status_note ? ` — ${item.status_note}` : ""}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="font-mono text-sky-300">{item.scheduled_date}</div>
                      <Badge
                        variant="outline"
                        className={
                          item.effective_status === "tentative"
                            ? "mt-1 border-amber-500/40 text-amber-300"
                            : "mt-1 border-emerald-500/40 text-emerald-300"
                        }
                      >
                        {item.effective_status}
                      </Badge>
                    </div>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card className="border-slate-800 bg-slate-900/50">
              <CardHeader>
                <CardTitle className="text-base">
                  Earnings Digest & Fundamental KPI Deltas ({selectedEntity.toUpperCase()})
                </CardTitle>
                <CardDescription>
                  {String(digestData?.entity_note ?? "Primary analytical scope KPIs with QoQ and YoY deltas.")}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="grid grid-cols-2 gap-2">
                  {((digestData?.kpi_changes as Array<Record<string, unknown>>) ?? []).map((kpi) => (
                    <div
                      key={String(kpi.metric_id)}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs"
                    >
                      <div className="text-slate-400">{String(kpi.metric_id)}</div>
                      <div className="mt-0.5 font-mono text-sm font-semibold text-white">
                        {String(kpi.latest_value)} {String(kpi.unit)}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-400">
                        {String(kpi.latest_period)} ({String(kpi.reporting_scope)})
                        {kpi.qoq_change_pct !== null && kpi.qoq_change_pct !== undefined
                          ? ` · QoQ ${Number(kpi.qoq_change_pct) >= 0 ? "+" : ""}${String(kpi.qoq_change_pct)}%`
                          : ""}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="text-xs font-semibold text-slate-300 pt-2">
                  Standalone vs Consolidated Quarterly Releases ({releases.length})
                </div>
                <div className="max-h-[180px] overflow-y-auto space-y-1.5 text-xs">
                  {releases.slice(0, 12).map((rel, idx) => (
                    <div
                      key={String(rel.release_id ?? idx)}
                      className="flex items-center justify-between rounded border border-slate-800/80 px-2.5 py-1.5"
                    >
                      <span className="font-mono text-slate-200">
                        {String(rel.calendar_period)} ({String(rel.financial_year)})
                      </span>
                      <span className="text-sky-300">{String(rel.reporting_scope)}</span>
                      <span className="text-slate-400">{String(rel.audit_status)}</span>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* 3. ACTIONS & YIELD */}
        <TabsContent value="actions" className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="border-slate-800 bg-slate-900/50">
              <CardHeader>
                <CardTitle className="text-base">
                  Action & Dividend Analytics ({selectedEntity.toUpperCase()})
                </CardTitle>
                <CardDescription>{actionAnalytics?.yield_note}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="flex justify-between border-b border-slate-800 pb-2">
                  <span className="text-slate-400">Dividend Count</span>
                  <span className="font-mono text-white">{actionAnalytics?.dividend_count ?? 0}</span>
                </div>
                <div className="flex justify-between border-b border-slate-800 pb-2">
                  <span className="text-slate-400">Trailing 12M DPS</span>
                  <span className="font-mono text-sky-300">
                    {actionAnalytics?.trailing_12m_dps ?? "N/A"} {actionAnalytics?.dividend_currency ?? ""}
                  </span>
                </div>
                <div className="flex justify-between border-b border-slate-800 pb-2">
                  <span className="text-slate-400">Frequency</span>
                  <span className="font-mono text-white">{actionAnalytics?.dividend_frequency ?? "none"}</span>
                </div>
                <div className="flex justify-between border-b border-slate-800 pb-2">
                  <span className="text-slate-400">Trailing Yield %</span>
                  <span className="font-mono text-emerald-300">
                    {actionAnalytics?.trailing_dividend_yield_pct !== null &&
                    actionAnalytics?.trailing_dividend_yield_pct !== undefined
                      ? `${actionAnalytics.trailing_dividend_yield_pct}%`
                      : "N/A"}
                  </span>
                </div>
                {actionAnalytics && actionAnalytics.splits_and_bonuses.length > 0 && (
                  <div className="pt-2 space-y-1">
                    <div className="font-semibold text-amber-300">Splits & Bonus History</div>
                    {actionAnalytics.splits_and_bonuses.map((sb, i) => (
                      <div key={i} className="text-slate-200">
                        {String(sb.ex_date ?? "")}: {String(sb.description ?? "")}
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
            <Card className="border-slate-800 bg-slate-900/50 lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Dividend History Chart</CardTitle>
              </CardHeader>
              <CardContent>
                {actionAnalytics && actionAnalytics.dividend_timeline.length > 0 ? (
                  <DividendHistoryChart analytics={actionAnalytics} />
                ) : (
                  <p className="text-xs text-slate-400">No cash dividend history recorded for this entity.</p>
                )}
              </CardContent>
            </Card>
          </div>
          <Card className="border-slate-800 bg-slate-900/50">
            <CardHeader>
              <CardTitle className="text-base">Reconciled Corporate Actions ({actionsList.length})</CardTitle>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2 pr-3">Ex-Date</th>
                    <th className="py-2 pr-3">Type</th>
                    <th className="py-2 pr-3">Description</th>
                    <th className="py-2 pr-3">Amount / Ratio</th>
                    <th className="py-2 pr-3">Provider</th>
                    <th className="py-2 pr-3">Validation</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {actionsList.map((a) => (
                    <tr key={a.action_id}>
                      <td className="py-2 pr-3 font-mono text-slate-200">{a.ex_date ?? a.record_date ?? "—"}</td>
                      <td className="py-2 pr-3 text-sky-300">{a.action_type}</td>
                      <td className="py-2 pr-3 text-slate-100">{a.original_description}</td>
                      <td className="py-2 pr-3 font-mono text-slate-200">
                        {a.dividend_amount ? `${a.dividend_amount} ${a.dividend_currency ?? ""}` : a.bonus_ratio ?? a.rights_ratio ?? "—"}
                      </td>
                      <td className="py-2 pr-3 text-slate-400">{a.primary_provider}</td>
                      <td className="py-2 pr-3 text-emerald-300">{a.validation_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* 4. EVENT STUDY REACTIONS */}
        <TabsContent value="reactions" className="mt-4 space-y-4">
          <Card className="border-slate-800 bg-slate-900/50">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <TrendingUp className="h-4 w-4 text-emerald-400" />
                Event-Window Market Reactions ({reactionsData?.display_name} · {reactionsData?.benchmark_symbol})
              </CardTitle>
              <CardDescription>{reactionsData?.attribution_note}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {reactionsData && reactionsData.reactions.length > 0 && (
                <EventReactionChart reactions={reactionsData.reactions} />
              )}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3">Session Date</th>
                      <th className="py-2 pr-3">Timing</th>
                      <th className="py-2 pr-3">Category</th>
                      <th className="py-2 pr-3">Event</th>
                      <th className="py-2 pr-3">T0 %</th>
                      <th className="py-2 pr-3">T+1 %</th>
                      <th className="py-2 pr-3">T+5 %</th>
                      <th className="py-2 pr-3">Excess T+5 %</th>
                      <th className="py-2 pr-3">Rel Vol</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(reactionsData?.reactions ?? []).map((r) => (
                      <tr key={r.event_id}>
                        <td className="py-2 pr-3 font-mono text-slate-200">{r.effective_session_date}</td>
                        <td className="py-2 pr-3 text-slate-400">{r.session_timing}</td>
                        <td className="py-2 pr-3 text-sky-300">{r.primary_category}</td>
                        <td className="py-2 pr-3 text-slate-100">{r.canonical_title}</td>
                        <td className="py-2 pr-3 font-mono">{r.t0_return_pct !== null && r.t0_return_pct !== undefined ? `${r.t0_return_pct.toFixed(2)}%` : "—"}</td>
                        <td className="py-2 pr-3 font-mono">{r.t1_return_pct !== null && r.t1_return_pct !== undefined ? `${r.t1_return_pct.toFixed(2)}%` : "—"}</td>
                        <td className="py-2 pr-3 font-mono">{r.t5_return_pct !== null && r.t5_return_pct !== undefined ? `${r.t5_return_pct.toFixed(2)}%` : "—"}</td>
                        <td className="py-2 pr-3 font-mono text-emerald-300">
                          {r.excess_t5_return_pct !== null && r.excess_t5_return_pct !== undefined ? `${r.excess_t5_return_pct.toFixed(2)}%` : "—"}
                        </td>
                        <td className="py-2 pr-3 font-mono text-amber-300">
                          {r.relative_volume_t0 !== null && r.relative_volume_t0 !== undefined ? `${r.relative_volume_t0.toFixed(2)}x` : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* 5. DOCUMENTS & RAG */}
        <TabsContent value="documents" className="mt-4 space-y-4">
          <Card className="border-slate-800 bg-slate-900/50">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <FileText className="h-4 w-4 text-purple-400" />
                    Corporate Document Search & RAG Explorer
                  </CardTitle>
                  <CardDescription>
                    BM25 lexical search spanning incremental `data/rag/corporate_index` and audited `data/rag/index`.
                  </CardDescription>
                </div>
                {isLocal && (
                  <Button size="sm" variant="outline" onClick={handleProcessDocs} disabled={busy === "proc-docs"}>
                    <Layers className="mr-1.5 h-3.5 w-3.5" />
                    Process & Index 5 Docs
                  </Button>
                )}
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex gap-2">
                <Input
                  value={docSearchQuery}
                  onChange={(e) => setDocSearchQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void handleDocSearch();
                  }}
                  placeholder="Search disclosures, XBRL notes, transcripts, annual reports…"
                  className="border-slate-700 bg-slate-950"
                />
                <Button onClick={handleDocSearch} disabled={busy === "search-docs"}>
                  Search Filings
                </Button>
              </div>
              {docSearchResult && (
                <div className="space-y-2">
                  <div className="text-xs text-slate-400">
                    Found {docSearchResult.citation_count} citation(s)
                  </div>
                  {docSearchResult.citations.map((cit) => (
                    <div
                      key={cit.chunk_id}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-sky-300">
                          [{cit.citation_id}] {cit.company_name} — {cit.title}
                        </span>
                        <Badge variant="outline" className="border-slate-700">
                          {cit.source_index} · {cit.has_page_numbers ? `p.${cit.page_numbers.join(",")}` : "non-PDF (no page#)"}
                        </Badge>
                      </div>
                      <p className="mt-1.5 text-slate-200">{cit.excerpt}</p>
                    </div>
                  ))}
                </div>
              )}
              <div className="overflow-x-auto pt-2">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3">Date</th>
                      <th className="py-2 pr-3">Format</th>
                      <th className="py-2 pr-3">Type</th>
                      <th className="py-2 pr-3">Title</th>
                      <th className="py-2 pr-3">Status</th>
                      <th className="py-2 pr-3">Chunks</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {documentsList.slice(0, 20).map((doc) => (
                      <tr key={doc.document_id}>
                        <td className="py-2 pr-3 font-mono text-slate-300">{doc.publication_date ?? "—"}</td>
                        <td className="py-2 pr-3 uppercase text-sky-300">{doc.file_format}</td>
                        <td className="py-2 pr-3 text-slate-400">{doc.document_type}</td>
                        <td className="py-2 pr-3 text-slate-100">{doc.title}</td>
                        <td className="py-2 pr-3 text-emerald-300">{doc.lifecycle_status}</td>
                        <td className="py-2 pr-3 font-mono">{doc.chunk_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* 6. PROVIDERS & BSE IMPORT */}
        <TabsContent value="coverage" className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="border-slate-800 bg-slate-900/50">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Activity className="h-4 w-4 text-sky-400" />
                  Provider Health & Capabilities
                </CardTitle>
                <CardDescription>
                  Honest disclosure of working feeds and external access controls (BSE Akamai HTTP 403).
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                {(providersStatus?.providers ?? []).map((p) => (
                  <div
                    key={p.provider_id}
                    className="rounded-lg border border-slate-800 bg-slate-950/70 p-3"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-white">{p.provider_id}</span>
                      <Badge
                        variant="outline"
                        className={
                          p.status === "blocked_403"
                            ? "border-rose-500/40 text-rose-300"
                            : p.status === "healthy"
                              ? "border-emerald-500/40 text-emerald-300"
                              : "border-amber-500/40 text-amber-300"
                        }
                      >
                        {p.status}
                      </Badge>
                    </div>
                    <p className="mt-1 text-slate-300">{p.message}</p>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card className="border-slate-800 bg-slate-900/50">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <ShieldAlert className="h-4 w-4 text-amber-400" />
                  Authorized Manual BSE Import (Local Loopback Only)
                </CardTitle>
                <CardDescription>
                  Because api.bseindia.com returns HTTP 403, paste official BSE JSON export rows below to ingest and reconcile directly.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <textarea
                  rows={8}
                  value={bseJsonText}
                  onChange={(e) => setBseJsonText(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-xs text-slate-100"
                />
                <div className="flex items-center justify-between gap-2">
                  <Button
                    onClick={handleBseImport}
                    disabled={!isLocal || busy === "bse-import"}
                  >
                    Import BSE Disclosures
                  </Button>
                  {bseImportStatus && (
                    <span className="text-xs text-emerald-300">{bseImportStatus}</span>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* 7. CORPORATE REPORTS */}
        <TabsContent value="reports" className="mt-4 space-y-4">
          <Card className="border-slate-800 bg-slate-900/50">
            <CardHeader>
              <CardTitle className="text-base">Corporate Research Studio Presets</CardTitle>
              <CardDescription>
                Generate traceable Markdown & JSON corporate briefings from verified warehouse and event data.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Select value={selectedReportType} onValueChange={setSelectedReportType}>
                  <SelectTrigger className="w-[320px] border-slate-700 bg-slate-950">
                    <SelectValue placeholder="Report template" />
                  </SelectTrigger>
                  <SelectContent>
                    {reportTemplates.map((t) => (
                      <SelectItem key={t.report_type} value={t.report_type}>
                        {t.title}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button onClick={handleGenerateReport} disabled={busy === "gen-report"}>
                  Generate Briefing
                </Button>
                {generatedReport && typeof generatedReport.markdown === "string" && (
                  <Button
                    variant="outline"
                    onClick={() => {
                      const blob = new Blob([String(generatedReport.markdown)], {
                        type: "text/markdown",
                      });
                      const url = URL.createObjectURL(blob);
                      const a = document.createElement("a");
                      a.href = url;
                      a.download = `${String(generatedReport.report_id ?? "corporate_report")}.md`;
                      a.click();
                      URL.revokeObjectURL(url);
                    }}
                  >
                    <Download className="mr-1.5 h-3.5 w-3.5" />
                    Export Markdown
                  </Button>
                )}
              </div>
              {generatedReport && (
                <pre className="max-h-[480px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-4 text-xs text-slate-200 whitespace-pre-wrap">
                  {String(generatedReport.markdown ?? "")}
                </pre>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      <EventDetailDrawer
        detail={selectedEventDetail}
        onClose={() => setSelectedEventDetail(null)}
      />
    </div>
  );
}
