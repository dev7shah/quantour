"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Archive,
  CheckCircle2,
  Clock,
  Database,
  FileText,
  Layers,
  Play,
  RefreshCw,
  RotateCcw,
  ServerCog,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useSystemCapabilities } from "@/lib/localMarket";
import {
  fetchLocalJobs,
  fetchLocalReviewQueue,
  fetchOperationsOverview,
  postCancelLocalJob,
  postCreateBackup,
  postLocalBackfill,
  postLocalSync,
  postProcessPendingDocs,
  postRetryLocalJob,
  postReviewQueueAction,
  type LocalReviewQueueResponse,
  type OperationsOverviewResponse,
  type OpsJobRecord,
} from "@/lib/operations";

function statusTone(status: string): "success" | "warning" | "destructive" | "secondary" | "outline" {
  const s = status.toLowerCase();
  if (["completed", "healthy", "current", "streaming", "recently_updated", "verified"].includes(s)) {
    return "success";
  }
  if (["delayed", "stale", "queued", "retrying", "requires_review", "partially_successful", "rate_limited", "waiting_for_publication", "degraded"].includes(s)) {
    return "warning";
  }
  if (["failed", "error", "blocked", "blocked_403", "interrupted", "cancelled"].includes(s)) {
    return "destructive";
  }
  return "secondary";
}

export default function DataOperationsPage() {
  const { localOpsEnabled, capabilities } = useSystemCapabilities();
  const deployment_mode = capabilities?.deployment_mode ?? "unknown";

  const [overview, setOverview] = useState<OperationsOverviewResponse | null>(null);
  const [jobs, setJobs] = useState<OpsJobRecord[]>([]);
  const [reviewQueue, setReviewQueue] = useState<LocalReviewQueueResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const loadData = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const ov = await fetchOperationsOverview(signal);
      setOverview(ov);
      if (localOpsEnabled) {
        const [jb, rq] = await Promise.all([
          fetchLocalJobs({ limit: 80 }, signal),
          fetchLocalReviewQueue(signal),
        ]);
        setJobs(jb.jobs);
        setReviewQueue(rq);
      } else {
        setJobs(ov.jobs_summary.recent_jobs ?? []);
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setErrorMsg(err instanceof Error ? err.message : "Failed to load Data Operations overview");
    } finally {
      setLoading(false);
    }
  }, [localOpsEnabled]);

  useEffect(() => {
    const ctrl = new AbortController();
    void loadData(ctrl.signal);
    return () => ctrl.abort();
  }, [loadData]);

  const runMutation = async (key: string, fn: () => Promise<string>) => {
    setBusyAction(key);
    setActionMsg(null);
    try {
      const msg = await fn();
      setActionMsg(msg);
      await loadData();
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Operation failed");
    } finally {
      setBusyAction(null);
    }
  };

  if (loading && !overview) {
    return <LoadingBlock title="Loading Data Operations Console..." rows={8} />;
  }

  if (errorMsg && !overview) {
    return <StateBanner variant="error" title="Operations overview unavailable" message={errorMsg} />;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <ServerCog className="size-5 text-[#1D4ED8]" />
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Data Operations &amp; Automation Control
            </h1>
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Unified provider catalog (17 sources), source-cadence freshness diagnostics, dataset versioning, durable jobs &amp; staging review queue.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={overview?.scheduler.running ? "success" : "secondary"} className="gap-1 text-xs">
            <Activity className="size-3" />
            Scheduler {overview?.scheduler.running ? `Running (${overview.scheduler.profile ?? "default"})` : "Idle / On-Demand"}
          </Badge>
          <Badge variant="outline" className="font-mono text-xs">
            Mode: {overview?.deployment_mode ?? deployment_mode}
          </Badge>
          <Button variant="outline" size="sm" onClick={() => void loadData()} disabled={loading} className="gap-1.5 text-xs">
            <RefreshCw className="size-3.5" />
            Refresh
          </Button>
        </div>
      </div>

      {actionMsg && (
        <div className="flex items-center justify-between rounded-lg border border-blue-200 bg-blue-50 px-3.5 py-2 text-xs text-blue-950">
          <span>{actionMsg}</span>
          <button type="button" onClick={() => setActionMsg(null)} className="text-blue-700 underline">
            Dismiss
          </button>
        </div>
      )}

      {/* Top KPI Cards */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="border-[#e2e8f0] shadow-none">
          <CardHeader className="pb-1.5">
            <CardDescription className="text-xs">Unified Providers</CardDescription>
            <CardTitle className="text-2xl tabular-nums">{overview?.providers.length ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="text-[11px] text-slate-600">
            Market, Corporate, RBI Macro, FBIL FX &amp; TRAI adapters
          </CardContent>
        </Card>

        <Card className="border-[#e2e8f0] shadow-none">
          <CardHeader className="pb-1.5">
            <CardDescription className="text-xs">Tracked Datasets</CardDescription>
            <CardTitle className="text-2xl tabular-nums">{overview?.freshness.datasets.length ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="text-[11px] text-slate-600">
            Cadence-aware freshness (hourly/daily/fortnightly/monthly/quarterly)
          </CardContent>
        </Card>

        <Card className="border-[#e2e8f0] shadow-none">
          <CardHeader className="pb-1.5">
            <CardDescription className="text-xs">Pending Human Review</CardDescription>
            <CardTitle className="text-2xl tabular-nums">{overview?.pending_review_total ?? 0}</CardTitle>
          </CardHeader>
          <CardContent className="text-[11px] text-slate-600">
            Quarantined or staged observations requiring approval
          </CardContent>
        </Card>

        <Card className="border-[#e2e8f0] shadow-none">
          <CardHeader className="pb-1.5">
            <CardDescription className="text-xs">Managed Storage</CardDescription>
            <CardTitle className="text-2xl tabular-nums">
              {(overview?.storage.total_mb ?? 0).toFixed(1)} MB
            </CardTitle>
          </CardHeader>
          <CardContent className="font-mono text-[11px] text-slate-600">
            Manifest v:{(overview?.versions.aggregate_version ?? "unknown").slice(0, 12)}
          </CardContent>
        </Card>
      </div>

      {/* Local Control Bar */}
      {localOpsEnabled ? (
        <Card className="border-[#dce3ed] bg-white shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Local Acquisition &amp; Maintenance Controls (Loopback Only)</CardTitle>
            <CardDescription className="text-xs">
              Execute incremental synchronization, document processing, or create verified atomic backups on local caches.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {(["all", "market", "corporate", "fundamentals", "regulatory", "documents"] as const).map((cat) => (
              <Button
                key={cat}
                size="sm"
                variant={cat === "all" ? "default" : "outline"}
                disabled={busyAction !== null}
                onClick={() =>
                  void runMutation(`sync-${cat}`, async () => {
                    const res = await postLocalSync({ category: cat, dry_run: false });
                    return `Sync (${cat}) submitted ${res.submitted} job(s), executed ${res.executed.length}.`;
                  })
                }
                className="gap-1.5 text-xs"
              >
                <Play className="size-3" />
                Sync {cat.charAt(0).toUpperCase() + cat.slice(1)}
              </Button>
            ))}
            <Button
              size="sm"
              variant="outline"
              disabled={busyAction !== null}
              onClick={() =>
                void runMutation("docs-proc", async () => {
                  const res = await postProcessPendingDocs(10);
                  return `Processed documents: ${JSON.stringify(res).slice(0, 140)}`;
                })
              }
              className="gap-1.5 text-xs"
            >
              <FileText className="size-3.5" />
              Process Pending Docs
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busyAction !== null}
              onClick={() =>
                void runMutation("backup", async () => {
                  const res = await postCreateBackup();
                  return `Verified backup created: ${String(res.backup_dir ?? res.status ?? "ok")}`;
                })
              }
              className="gap-1.5 text-xs"
            >
              <Archive className="size-3.5" />
              Create Verified Backup
            </Button>
          </CardContent>
        </Card>
      ) : (
        <StateBanner
          variant="info"
          title="Read-Only Public Telemetry View"
          message="Dataset versions, provider capabilities, and freshness telemetry are visible in read-only mode. Mutation triggers, scheduler jobs, and backup tools require a local loopback deployment."
        />
      )}

      <Tabs defaultValue="freshness">
        <TabsList>
          <TabsTrigger value="freshness">Freshness &amp; Lag</TabsTrigger>
          <TabsTrigger value="providers">Providers ({overview?.providers.length ?? 0})</TabsTrigger>
          <TabsTrigger value="jobs">Jobs &amp; Backfills</TabsTrigger>
          <TabsTrigger value="versions">Versions &amp; Storage</TabsTrigger>
          <TabsTrigger value="review">Review Queue ({reviewQueue?.total_pending_review ?? overview?.pending_review_total ?? 0})</TabsTrigger>
        </TabsList>

        <TabsContent value="freshness" className="mt-3 space-y-3">
          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="text-base">Source-Cadence-Aware Dataset Freshness</CardTitle>
              <CardDescription className="text-xs">
                Evaluated {overview?.freshness.evaluated_at_utc}. Distinguishes expected publication delays from provider outages or processing lag.
              </CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-2 pr-3 font-medium">Dataset</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 pr-3 font-medium">Delay Root Cause</th>
                    <th className="py-2 pr-3 font-medium">Latest Observation</th>
                    <th className="py-2 pr-3 font-medium">Age (Days)</th>
                    <th className="py-2 pr-3 font-medium">Cadence</th>
                    <th className="py-2 font-medium text-right">Records / Chunks</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(overview?.freshness.datasets ?? []).map((ds) => (
                    <tr key={ds.dataset_id} className="hover:bg-slate-50/70">
                      <td className="py-2 pr-3 font-medium text-slate-900">
                        <div>{ds.display_name}</div>
                        <div className="font-mono text-[10px] text-slate-500">{ds.dataset_id}</div>
                      </td>
                      <td className="py-2 pr-3">
                        <Badge variant={statusTone(ds.freshness_status)} className="text-[10px]">
                          {ds.freshness_status}
                        </Badge>
                      </td>
                      <td className="py-2 pr-3 font-mono text-[11px] text-slate-700">{ds.delay_cause}</td>
                      <td className="py-2 pr-3 tabular-nums text-slate-700">
                        {ds.latest_observation ?? ds.latest_publication ?? ds.latest_acquisition ?? "—"}
                      </td>
                      <td className="py-2 pr-3 tabular-nums text-slate-700">
                        {ds.age_days !== null && ds.age_days !== undefined ? ds.age_days.toFixed(1) : "—"}
                      </td>
                      <td className="py-2 pr-3 text-slate-600">{ds.expected_observation_cadence ?? "—"}</td>
                      <td className="py-2 text-right font-mono tabular-nums text-slate-800">
                        {ds.record_count ?? ds.chunk_count ?? "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="providers" className="mt-3">
          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="text-base">Centralized Provider Registry (17 Adapters)</CardTitle>
              <CardDescription className="text-xs">
                Honest source capabilities and blocked/manual-import states (including BSE HTTP 403 and FBIL reCAPTCHA).
              </CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-2 pr-3 font-medium">Provider</th>
                    <th className="py-2 pr-3 font-medium">Health</th>
                    <th className="py-2 pr-3 font-medium">Categories</th>
                    <th className="py-2 pr-3 font-medium">Cadence</th>
                    <th className="py-2 pr-3 font-medium">Deployment</th>
                    <th className="py-2 font-medium">Note</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(overview?.providers ?? []).map((p) => {
                    const effectiveHealth = p.live_health?.status ?? p.health_status;
                    return (
                      <tr key={p.provider_id} className="hover:bg-slate-50/70">
                        <td className="py-2 pr-3">
                          <div className="font-medium text-slate-900">{p.display_name}</div>
                          <div className="font-mono text-[10px] text-slate-500">{p.provider_id}</div>
                        </td>
                        <td className="py-2 pr-3">
                          <Badge variant={statusTone(effectiveHealth)} className="text-[10px]">
                            {effectiveHealth}
                          </Badge>
                        </td>
                        <td className="py-2 pr-3 text-slate-600">{p.data_categories.join(", ")}</td>
                        <td className="py-2 pr-3 text-slate-600">{p.publication_cadence}</td>
                        <td className="py-2 pr-3">
                          <span className="font-mono text-[10px] text-slate-700">
                            {p.local_available ? "local" : "-"} / {p.hosted_eligible ? "hosted" : "local-only"}
                          </span>
                        </td>
                        <td className="py-2 text-[11px] text-slate-600">
                          {p.live_health?.message ?? p.status_note ?? p.description}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="jobs" className="mt-3 space-y-3">
          {localOpsEnabled && (
            <Card className="border-[#e2e8f0] shadow-none">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Historical Backfill Queue</CardTitle>
              </CardHeader>
              <CardContent className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busyAction !== null}
                  onClick={() =>
                    void runMutation("bf-market", async () => {
                      const res = await postLocalBackfill({ category: "market", years: 5 });
                      return `Market backfill queued: ${res.submitted_job.job_id} (${res.submitted_job.state})`;
                    })
                  }
                  className="text-xs"
                >
                  <Clock className="mr-1.5 size-3.5" />
                  Run Market 5y Backfill
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busyAction !== null}
                  onClick={() =>
                    void runMutation("bf-corp", async () => {
                      const res = await postLocalBackfill({ category: "corporate", months: 24 });
                      return `Corporate 24m backfill queued: ${res.submitted_job.job_id}`;
                    })
                  }
                  className="text-xs"
                >
                  <Clock className="mr-1.5 size-3.5" />
                  Run Corporate 24m Backfill
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busyAction !== null}
                  onClick={() =>
                    void runMutation("bf-reg", async () => {
                      const res = await postLocalBackfill({ category: "regulatory", years: 5 });
                      return `Regulatory 5y backfill queued: ${res.submitted_job.job_id}`;
                    })
                  }
                  className="text-xs"
                >
                  <Clock className="mr-1.5 size-3.5" />
                  Run Regulatory 5y Backfill
                </Button>
              </CardContent>
            </Card>
          )}

          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="text-base">Durable Operational Jobs Ledger</CardTitle>
              <CardDescription className="text-xs">
                Total: {overview?.jobs_summary.jobs_total ?? jobs.length} · Completed: {overview?.jobs_summary.completed ?? 0} · Failed: {overview?.jobs_summary.failed ?? 0}
              </CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              {jobs.length === 0 ? (
                <div className="py-6 text-center text-xs text-slate-500">No recorded jobs in the operational ledger yet.</div>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="py-2 pr-3 font-medium">Job ID</th>
                      <th className="py-2 pr-3 font-medium">Type</th>
                      <th className="py-2 pr-3 font-medium">Provider</th>
                      <th className="py-2 pr-3 font-medium">State</th>
                      <th className="py-2 pr-3 font-medium">Attempts</th>
                      <th className="py-2 pr-3 font-medium text-right">Records</th>
                      {localOpsEnabled && <th className="py-2 font-medium text-right">Actions</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {jobs.map((j) => (
                      <tr key={j.job_id} className="hover:bg-slate-50/70">
                        <td className="py-2 pr-3 font-mono text-[11px] text-slate-800">{j.job_id.slice(0, 16)}</td>
                        <td className="py-2 pr-3 font-medium text-slate-900">{j.job_type}</td>
                        <td className="py-2 pr-3 text-slate-600">{j.provider_id ?? "—"}</td>
                        <td className="py-2 pr-3">
                          <Badge variant={statusTone(j.state)} className="text-[10px]">
                            {j.state}
                          </Badge>
                        </td>
                        <td className="py-2 pr-3 tabular-nums text-slate-600">
                          {j.attempt_count}/{j.max_attempts}
                        </td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-800">
                          {Object.values(j.record_counts ?? {}).reduce((a, b) => a + b, 0)}
                        </td>
                        {localOpsEnabled && (
                          <td className="py-2 text-right space-x-1">
                            {(j.state === "failed" || j.state === "interrupted" || j.state === "cancelled") && (
                              <Button
                                size="sm"
                                variant="outline"
                                className="h-6 px-2 text-[10px]"
                                onClick={() =>
                                  void runMutation(`retry-${j.job_id}`, async () => {
                                    const updated = await postRetryLocalJob(j.job_id);
                                    return `Job ${updated.job_id} reset to ${updated.state}`;
                                  })
                                }
                              >
                                <RotateCcw className="mr-1 size-3" />
                                Retry
                              </Button>
                            )}
                            {(j.state === "queued" || j.state === "pending" || j.state === "scheduled") && (
                              <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 px-2 text-[10px] text-rose-700"
                                onClick={() =>
                                  void runMutation(`cancel-${j.job_id}`, async () => {
                                    const updated = await postCancelLocalJob(j.job_id);
                                    return `Job ${updated.job_id} -> ${updated.state}`;
                                  })
                                }
                              >
                                Cancel
                              </Button>
                            )}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="versions" className="mt-3 grid gap-4 lg:grid-cols-2">
          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Layers className="size-4 text-[#1D4ED8]" />
                Independent Component Versions
              </CardTitle>
              <CardDescription className="font-mono text-xs">
                Aggregate hash: {overview?.versions.aggregate_version ?? "unknown"}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              {Object.entries(overview?.versions.components ?? {}).map(([name, info]) => (
                <div key={name} className="flex items-center justify-between rounded-md border border-slate-200 px-3 py-2">
                  <div>
                    <div className="font-medium text-slate-900">{name}</div>
                    <div className="font-mono text-[10px] text-slate-500">
                      {info.path ?? "—"} {info.chunk_count ? `· ${info.chunk_count} chunks` : ""}
                      {info.observations ? `· ${info.observations} obs` : ""}
                    </div>
                  </div>
                  <Badge variant={info.exists ? "outline" : "secondary"} className="font-mono text-[10px]">
                    {info.version ?? (info.exists ? "present" : "absent")}
                  </Badge>
                </div>
              ))}
            </CardContent>
          </Card>

          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Database className="size-4 text-[#0F766E]" />
                Storage Footprints
              </CardTitle>
              <CardDescription className="text-xs">
                Total managed data root footprint: {(overview?.storage.total_mb ?? 0).toFixed(2)} MB
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              {(overview?.storage.buckets ?? []).length === 0 ? (
                <div className="text-slate-500">Storage breakdown hidden in public mode.</div>
              ) : (
                (overview?.storage.buckets ?? []).map((b) => (
                  <div key={b.bucket} className="flex items-center justify-between rounded-md border border-slate-200 px-3 py-2">
                    <span className="font-medium text-slate-800">{b.bucket}</span>
                    <span className="font-mono tabular-nums text-slate-700">{b.size_mb.toFixed(2)} MB</span>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="review" className="mt-3">
          <Card className="border-[#e2e8f0] shadow-none">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <ShieldCheck className="size-4 text-emerald-600" />
                Financial &amp; Disclosure Reconciliation Queue
              </CardTitle>
              <CardDescription className="text-xs">
                Candidate extracted metrics or conflicting disclosures awaiting human verification before DuckDB promotion.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-xs">
              {!localOpsEnabled ? (
                <div className="text-slate-600">Review queue mutations are disabled in public deployments.</div>
              ) : !reviewQueue || reviewQueue.total_pending_review === 0 ? (
                <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-4 text-center text-emerald-900">
                  Zero items pending human review. All automated validation rules are clean.
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="text-slate-700">
                    Staged fundamentals: {reviewQueue.fundamentals_staged_pending} · Corporate: {reviewQueue.corporate_review_count} · Regulatory quarantined: {reviewQueue.regulatory_quarantined_count}
                  </div>
                  {reviewQueue.fundamentals_items.map((item) => (
                    <div key={item.staged_id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 px-3 py-2">
                      <div>
                        <div className="font-medium text-slate-900">
                          {item.company_id} · {item.metric_id} ({item.period_id}, {item.reporting_scope})
                        </div>
                        <div className="font-mono text-[11px] text-slate-600">
                          Value: {item.value ?? "null"} {item.unit ?? ""} · {item.validation_notes ?? item.validation_status}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 gap-1 text-[11px] text-emerald-700"
                          onClick={() =>
                            void runMutation(`app-${item.staged_id}`, async () => {
                              await postReviewQueueAction({
                                action: "approve",
                                staged_ids: [item.staged_id],
                                batch_id: item.batch_id,
                                reason: "Approved via Operations UI",
                                promote: true,
                              });
                              return `Approved staged observation ${item.staged_id}`;
                            })
                          }
                        >
                          <CheckCircle2 className="size-3.5" />
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 gap-1 text-[11px] text-rose-700"
                          onClick={() =>
                            void runMutation(`rej-${item.staged_id}`, async () => {
                              await postReviewQueueAction({
                                action: "reject",
                                staged_ids: [item.staged_id],
                                batch_id: item.batch_id,
                                reason: "Rejected via Operations UI",
                                promote: false,
                              });
                              return `Rejected staged observation ${item.staged_id}`;
                            })
                          }
                        >
                          <XCircle className="size-3.5" />
                          Reject
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
