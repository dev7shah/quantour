"use client";

import { useEffect, useState } from "react";
import {
  BookOpenCheck,
  Download,
  FileCode2,
  FileJson,
  FileSpreadsheet,
  FileText,
  Printer,
} from "lucide-react";
import { LoadingBlock, StateBanner } from "@/components/common/StateBanner";
import { ReportBuilderPanel } from "@/components/reports/ReportBuilderPanel";
import { ReportEditorialView } from "@/components/reports/ReportEditorialView";
import { ReportValidationAndEvidence } from "@/components/reports/ReportValidationAndEvidence";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { postExportReport } from "@/lib/api/client";
import {
  fetchUnifiedBriefingsCatalog,
  postGenerateUnifiedBriefing,
  type UnifiedBriefingCatalogResponse,
  type UnifiedBriefingResponse,
} from "@/lib/operations";
import {
  useGenerateReport,
  useHealth,
  useReportArtifact,
  useReportArtifacts,
  useReportConfig,
  useReviewReport,
  useValidateReport,
} from "@/lib/api/queries";
import type {
  ReportArtifactModel,
  ReportArtifactSummaryModel,
  ReportClaimRecordModel,
  ReportConfigModel,
  ReportExportFormatLiteral,
  ReportTableSpecModel,
} from "@/lib/api/types";
import { getDefaultScopeForIndustry } from "@/lib/constants";
import { useGlobalFilters } from "@/lib/filters";

const SESSION_STORAGE_KEY = "quantour_phase8_session_reports_v1";

function triggerDownload(content: string, filename: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function summarizeClientArtifact(a: ReportArtifactModel): ReportArtifactSummaryModel {
  return {
    report_id: a.report_id,
    report_title: a.report_title,
    subtitle: a.subtitle,
    report_type: a.report_type,
    industry_id: a.config.industry_id,
    reporting_period: a.config.reporting_period,
    comparison_period: a.config.comparison_period ?? null,
    company_ids: a.config.company_ids ?? [],
    reporting_scope:
      a.config.reporting_scope ?? getDefaultScopeForIndustry(a.config.industry_id),
    synthesis_mode: a.generation_metadata.synthesis_mode_effective,
    dataset_version: a.dataset_version,
    index_version: a.index_version ?? null,
    generated_at: a.generated_at,
    content_sha256: a.content_sha256,
    review_state: a.validation.review_state,
    validation_passed: a.validation.validation_passed,
    material_changes_count: (a.material_changes ?? []).length,
    sections_count: (a.sections ?? []).length,
    sources_count: (a.source_references ?? []).length,
  };
}

export default function ResearchStudioPage() {
  const { industryId, periodId, scopeGroup } = useGlobalFilters();
  const configQuery = useReportConfig(industryId);
  const artifactsQuery = useReportArtifacts(industryId);
  const health = useHealth().data;
  const isPresetOnlyPublic =
    health?.deployment_mode === "public" &&
    (Boolean(health?.is_synthetic_demo) || health?.deployment_policy !== "owner_full_data");

  const bundledList = artifactsQuery.data?.items ?? [];
  const defaultBundledId = bundledList[0]?.report_id ?? null;

  const [selectedBundledId, setSelectedBundledId] = useState<string | null>(null);
  const [activeArtifact, setActiveArtifact] = useState<ReportArtifactModel | null>(null);
  const [sessionArtifacts, setSessionArtifacts] = useState<Record<string, ReportArtifactModel>>({});
  const [inspectedClaim, setInspectedClaim] = useState<ReportClaimRecordModel | null>(null);
  const [exportStatusMsg, setExportStatusMsg] = useState<string | null>(null);

  // Unified Cross-Source Briefings (Part 4)
  const [briefingCatalog, setBriefingCatalog] = useState<UnifiedBriefingCatalogResponse | null>(null);
  const [selectedBriefingId, setSelectedBriefingId] = useState<string>("daily_intelligence_briefing");
  const [briefingCompanyId, setBriefingCompanyId] = useState<string>("hdfc");
  const [activeBriefing, setActiveBriefing] = useState<UnifiedBriefingResponse | null>(null);
  const [briefingBusy, setBriefingBusy] = useState(false);
  const [briefingError, setBriefingError] = useState<string | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    void fetchUnifiedBriefingsCatalog(ctrl.signal)
      .then((cat) => setBriefingCatalog(cat))
      .catch(() => {});
    return () => ctrl.abort();
  }, []);

  const handleGenerateBriefing = async (exportFmt: "json" | "markdown" | "html" = "markdown") => {
    setBriefingBusy(true);
    setBriefingError(null);
    try {
      const res = await postGenerateUnifiedBriefing({
        briefing_id: selectedBriefingId,
        company_id: briefingCompanyId,
        export_format: exportFmt,
      });
      setActiveBriefing(res);
      if (exportFmt === "html" && res.exported_content) {
        triggerDownload(res.exported_content, `${res.briefing_id}_${briefingCompanyId}.html`, "text/html;charset=utf-8");
      } else if (exportFmt === "markdown" && res.exported_content) {
        setExportStatusMsg(`Generated ${res.title}`);
      }
    } catch (err) {
      setBriefingError(err instanceof Error ? err.message : "Failed to generate unified briefing");
    } finally {
      setBriefingBusy(false);
    }
  };

  const [draftConfig, setDraftConfig] = useState<ReportConfigModel>({
    industry_id: industryId,
    report_type:
      industryId === "banking"
        ? "quarterly_banking_benchmark"
        : "quarterly_industry_benchmark",
    company_ids:
      industryId === "banking" ? ["hdfc", "icici", "axis"] : ["jio", "airtel", "vi"],
    reporting_period: periodId || "2026-Q3",
    comparison_period: "2026-Q2",
    selected_sections: [],
    metrics: [],
    reporting_scope: scopeGroup || getDefaultScopeForIndustry(industryId),
    research_depth: "standard",
    synthesis_mode: "deterministic",
    include_rag_evidence: true,
    max_rag_passages_per_topic: 4,
    max_charts: 6,
  });

  // Reset active preview and sync draftConfig defaults cleanly whenever industry switches
  useEffect(() => {
    setSelectedBundledId(null);
    setActiveArtifact(null);
    setInspectedClaim(null);
    setExportStatusMsg(null);
  }, [industryId]);

  useEffect(() => {
    if (!configQuery.data) return;
    const defaultReportType =
      industryId === "banking"
        ? "quarterly_banking_benchmark"
        : "quarterly_industry_benchmark";
    const tmpl =
      configQuery.data.templates.find((t) => t.report_type === defaultReportType) ??
      configQuery.data.templates[0];
    if (!tmpl) return;

    setDraftConfig((prev) => {
      if (prev.industry_id === industryId && (prev.selected_sections ?? []).length > 0) {
        return prev;
      }
      const depth = prev.research_depth ?? "standard";
      return {
        ...prev,
        industry_id: industryId,
        report_type: tmpl.report_type,
        company_ids: [...(tmpl.default_companies ?? configQuery.data.companies.map((c) => c.company_id))],
        reporting_scope:
          tmpl.default_scope_group ?? getDefaultScopeForIndustry(industryId),
        selected_sections: [
          ...(tmpl.default_sections_by_depth?.[depth] ??
            tmpl.supported_sections ??
            []),
        ],
        metrics: [
          ...(tmpl.default_metrics ??
            configQuery.data.metrics.map((m) => m.metric_id)),
        ],
      };
    });
  }, [configQuery.data, industryId]);

  // Restore session reports from browser localStorage (stateless free-tier safe)
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(SESSION_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as Record<string, ReportArtifactModel>;
        if (parsed && typeof parsed === "object") {
          setSessionArtifacts(parsed);
        }
      }
    } catch {
      // Ignore storage errors cleanly
    }
  }, []);

  // Select default bundled report cleanly once artifacts load
  const effectiveBundledId = selectedBundledId ?? defaultBundledId;
  const bundledDetailQuery = useReportArtifact(
    activeArtifact && sessionArtifacts[activeArtifact.report_id]
      ? null
      : effectiveBundledId,
  );

  useEffect(() => {
    if (!activeArtifact && bundledDetailQuery.data) {
      setActiveArtifact(bundledDetailQuery.data);
    }
  }, [activeArtifact, bundledDetailQuery.data]);

  const persistSessionArtifact = (art: ReportArtifactModel) => {
    setSessionArtifacts((prev) => {
      const next = { [art.report_id]: art, ...prev };
      const keys = Object.keys(next).slice(0, 6);
      const bounded: Record<string, ReportArtifactModel> = {};
      for (const k of keys) {
        const item = next[k];
        if (item) bounded[k] = item;
      }
      try {
        window.localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(bounded));
      } catch {
        // Ignore quota limits
      }
      return bounded;
    });
  };

  const generateMutation = useGenerateReport({
    onSuccess: (artifact) => {
      setActiveArtifact(artifact);
      persistSessionArtifact(artifact);
      setExportStatusMsg(null);
    },
  });

  const validateMutation = useValidateReport({
    onSuccess: (artifact) => {
      setActiveArtifact(artifact);
      persistSessionArtifact(artifact);
    },
  });

  const reviewMutation = useReviewReport({
    onSuccess: (artifact) => {
      setActiveArtifact(artifact);
      persistSessionArtifact(artifact);
    },
  });

  const handleSelectArtifactId = (reportId: string) => {
    setExportStatusMsg(null);
    if (sessionArtifacts[reportId]) {
      setActiveArtifact(sessionArtifacts[reportId]);
      setSelectedBundledId(null);
      return;
    }
    setActiveArtifact(null);
    setSelectedBundledId(reportId);
  };

  const handleExportFormat = async (fmt: ReportExportFormatLiteral) => {
    if (!activeArtifact) return;
    setExportStatusMsg(null);
    try {
      const body = await postExportReport({ artifact: activeArtifact, format: fmt });
      const extMap: Record<ReportExportFormatLiteral, [string, string]> = {
        html: [`${activeArtifact.report_id}.html`, "text/html;charset=utf-8"],
        markdown: [`${activeArtifact.report_id}.md`, "text/markdown;charset=utf-8"],
        csv: [`${activeArtifact.report_id}_tables.csv`, "text/csv;charset=utf-8"],
        json: [`${activeArtifact.report_id}.json`, "application/json;charset=utf-8"],
      };
      const [fname, mime] = extMap[fmt];
      triggerDownload(body, fname, mime);
      setExportStatusMsg(`Exported ${fname}`);
    } catch (err) {
      setExportStatusMsg(err instanceof Error ? err.message : "Export failed");
    }
  };

  const handleDownloadTableCsv = (tbl: ReportTableSpecModel) => {
    const cols = tbl.columns ?? [];
    const header = cols
      .map((c) => `"${(c.label + (c.unit ? ` (${c.unit})` : "")).replaceAll('"', '""')}"`)
      .join(",");
    const lines = (tbl.rows ?? []).map((row) =>
      cols
        .map((c) => `"${String(row[c.key] ?? "").replaceAll('"', '""')}"`)
        .join(","),
    );
    triggerDownload(`\ufeff${[header, ...lines].join("\n")}`, `${tbl.table_id}.csv`, "text/csv;charset=utf-8");
  };

  const sessionHistory = Object.values(sessionArtifacts).map(summarizeClientArtifact);

  if (configQuery.isLoading) {
    return (
      <div className="space-y-4">
        <LoadingBlock rows={6} />
        <LoadingBlock rows={8} />
      </div>
    );
  }

  if (configQuery.isError || !configQuery.data) {
    return (
      <StateBanner
        variant="error"
        title="Unable to load Research Studio configuration"
        message={configQuery.error?.message ?? "Ensure the FastAPI server is running."}
      />
    );
  }

  const displayedArtifact = activeArtifact ?? bundledDetailQuery.data ?? null;

  return (
    <div className="space-y-5">
      {/* Studio Page Header */}
      <div className="no-print flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <BookOpenCheck className="size-5 text-[#1D4ED8]" />
            <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.035em] text-[#111d31] sm:text-[30px]">
              Research Studio &amp; Automated Briefings
            </h1>
            <span className="rounded border border-blue-200 bg-blue-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#1D4ED8]">
              Phase 8
            </span>
          </div>
          <p className="mt-0.5 text-xs text-[#475569]">
            Generate, verify, review, and export institution-grade industry research briefings backed by DuckDB &amp; hybrid document RAG.
          </p>
        </div>

        {/* Export Controls */}
        {displayedArtifact ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="default"
              size="sm"
              onClick={() => window.print()}
              className="gap-1.5 text-xs"
            >
              <Printer className="size-3.5" />
              Print / Save PDF
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleExportFormat("html")}
              className="gap-1 text-xs"
            >
              <FileCode2 className="size-3.5" />
              HTML
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleExportFormat("markdown")}
              className="gap-1 text-xs"
            >
              <FileText className="size-3.5" />
              Markdown
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleExportFormat("csv")}
              className="gap-1 text-xs"
            >
              <FileSpreadsheet className="size-3.5" />
              CSV
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleExportFormat("json")}
              className="gap-1 text-xs"
            >
              <FileJson className="size-3.5" />
              JSON
            </Button>
          </div>
        ) : null}
      </div>

      {exportStatusMsg ? (
        <div className="no-print flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs text-emerald-900">
          <Download className="size-3.5" />
          <span>{exportStatusMsg}</span>
        </div>
      ) : null}

      <ReportBuilderPanel
        publicDemo={isPresetOnlyPublic}
        configOptions={configQuery.data}
        bundledArtifacts={bundledList}
        sessionHistory={sessionHistory}
        activeReportId={displayedArtifact?.report_id ?? null}
        draftConfig={draftConfig}
        onChangeConfig={setDraftConfig}
        onGenerate={() => generateMutation.mutate({ config: draftConfig, save_artifact: false })}
        isGenerating={generateMutation.isPending}
        onSelectArtifactId={handleSelectArtifactId}
        generateError={generateMutation.error?.message ?? null}
      />

      {generateMutation.isPending || (bundledDetailQuery.isLoading && !displayedArtifact) ? (
        <LoadingBlock rows={10} />
      ) : displayedArtifact ? (
        <>
          <ReportValidationAndEvidence
            artifact={displayedArtifact}
            onRevalidate={() => validateMutation.mutate({ artifact: displayedArtifact })}
            isRevalidating={validateMutation.isPending}
            onSubmitReview={(reviewerName, notes, approved) =>
              reviewMutation.mutate({
                artifact: displayedArtifact,
                reviewer_name: reviewerName,
                notes,
                approved,
              })
            }
            isSubmittingReview={reviewMutation.isPending}
            reviewError={reviewMutation.error?.message ?? null}
            inspectedClaim={inspectedClaim}
            onCloseClaimInspector={() => setInspectedClaim(null)}
          />

          <ReportEditorialView
            artifact={displayedArtifact}
            onInspectClaim={setInspectedClaim}
            onDownloadTableCsv={handleDownloadTableCsv}
          />
        </>
      ) : (
        <StateBanner
          variant="info"
          title="No report loaded yet"
          message="Select a bundled deliverable above or click Generate Report to synthesize a verified research briefing."
        />
      )}

      {/* Unified Cross-Source Research Studio Briefings */}
      <Card className="no-print border-[#dce3ed] bg-white shadow-none">
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">Unified &amp; Cross-Source Research Briefings</CardTitle>
              <CardDescription className="text-xs">
                Deterministic cross-domain briefings connecting fundamentals, market data, corporate disclosures, and RBI/TRAI macro series.
              </CardDescription>
            </div>
            <Badge variant="outline" className="font-mono text-[10px]">
              No External LLM Required
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Briefing Template</label>
              <Select value={selectedBriefingId} onValueChange={setSelectedBriefingId}>
                <SelectTrigger className="h-9 w-[280px] text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(briefingCatalog?.unified_briefings ?? [
                    { briefing_id: "daily_intelligence_briefing", title: "Daily Intelligence Briefing" },
                    { briefing_id: "weekly_banking_intelligence", title: "Weekly Banking Intelligence" },
                    { briefing_id: "weekly_telecom_intelligence", title: "Weekly Telecom Intelligence" },
                    { briefing_id: "earnings_intelligence_report", title: "Earnings Intelligence Report" },
                    { briefing_id: "macroeconomic_briefing", title: "Macroeconomic & Regulatory Briefing" },
                    { briefing_id: "company_research_briefing", title: "Company Research Briefing" },
                  ]).map((b) => (
                    <SelectItem key={b.briefing_id} value={b.briefing_id}>
                      {b.title}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Focus Company</label>
              <Select value={briefingCompanyId} onValueChange={setBriefingCompanyId}>
                <SelectTrigger className="h-9 w-[170px] text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="hdfc">HDFC Bank</SelectItem>
                  <SelectItem value="icici">ICICI Bank</SelectItem>
                  <SelectItem value="axis">Axis Bank</SelectItem>
                  <SelectItem value="jio">Reliance Jio / JPL</SelectItem>
                  <SelectItem value="airtel">Bharti Airtel</SelectItem>
                  <SelectItem value="vi">Vodafone Idea</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <Button
              size="sm"
              disabled={briefingBusy}
              onClick={() => void handleGenerateBriefing("markdown")}
              className="h-9 text-xs"
            >
              {briefingBusy ? "Generating..." : "Generate Unified Briefing"}
            </Button>
            {activeBriefing?.exported_content && (
              <>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    triggerDownload(
                      activeBriefing.exported_content ?? "",
                      `${activeBriefing.briefing_id}_${briefingCompanyId}.md`,
                      "text/markdown;charset=utf-8",
                    )
                  }
                  className="h-9 text-xs"
                >
                  Download MD
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={briefingBusy}
                  onClick={() => void handleGenerateBriefing("html")}
                  className="h-9 text-xs"
                >
                  Download HTML
                </Button>
              </>
            )}
          </div>
          {briefingError && (
            <div className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">{briefingError}</div>
          )}
          {activeBriefing && (
            <div className="space-y-2 rounded-lg border border-slate-200 bg-[#f8fafc] p-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-slate-900">{activeBriefing.title}</div>
                <span className="font-mono text-[10px] text-slate-600">
                  As-of {activeBriefing.data_as_of_date} · Scope: {activeBriefing.financial_scope}
                </span>
              </div>
              {activeBriefing.exported_content && (
                <pre className="max-h-[420px] overflow-auto rounded border border-slate-200 bg-white p-3 font-mono text-[11px] text-slate-800 whitespace-pre-wrap">
                  {activeBriefing.exported_content}
                </pre>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
