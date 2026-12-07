"use client";

import { BookOpenCheck, Play, Sparkles } from "lucide-react";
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
import type {
  ReportArtifactSummaryModel,
  ReportConfigModel,
  ReportConfigOptionsResponse,
  ReportSectionKeyLiteral,
  ReportTypeLiteral,
  ResearchDepthLiteral,
  SynthesisModeLiteral,
} from "@/lib/api/types";

export interface ReportBuilderPanelProps {
  publicDemo?: boolean;
  configOptions: ReportConfigOptionsResponse;
  bundledArtifacts: ReportArtifactSummaryModel[];
  sessionHistory: ReportArtifactSummaryModel[];
  activeReportId: string | null;
  draftConfig: ReportConfigModel;
  onChangeConfig: (next: ReportConfigModel) => void;
  onGenerate: () => void;
  isGenerating: boolean;
  onSelectArtifactId: (reportId: string) => void;
  generateError?: string | null;
}

export function ReportBuilderPanel({
  publicDemo = false,
  configOptions,
  bundledArtifacts,
  sessionHistory,
  activeReportId,
  draftConfig,
  onChangeConfig,
  onGenerate,
  isGenerating,
  onSelectArtifactId,
  generateError,
}: ReportBuilderPanelProps) {
  const templates = configOptions.templates;
  const activeTemplate =
    templates.find((t) => t.report_type === draftConfig.report_type) ?? templates[0];

  const handleReportTypeChange = (nextType: ReportTypeLiteral) => {
    const tmpl = templates.find((t) => t.report_type === nextType);
    if (!tmpl) return;
    const depth = draftConfig.research_depth ?? "standard";
    const defSections =
      tmpl.default_sections_by_depth?.[depth] ?? tmpl.supported_sections ?? [];
    onChangeConfig({
      ...draftConfig,
      report_type: nextType,
      company_ids: [
        ...(tmpl.default_companies ??
          (draftConfig.industry_id === "banking"
            ? ["hdfc", "icici", "axis"]
            : ["jio", "airtel", "vi"])),
      ],
      reporting_scope:
        tmpl.default_scope_group ??
        (draftConfig.industry_id === "banking"
          ? "banking_standalone"
          : "india_operator_reported"),
      selected_sections: [...defSections],
      metrics: [...(tmpl.default_metrics ?? draftConfig.metrics ?? [])],
    });
  };

  const handleDepthChange = (nextDepth: ResearchDepthLiteral) => {
    const defSections =
      activeTemplate?.default_sections_by_depth?.[nextDepth] ??
      activeTemplate?.supported_sections ??
      [];
    onChangeConfig({
      ...draftConfig,
      research_depth: nextDepth,
      selected_sections: [...defSections],
    });
  };

  const toggleCompany = (cid: string) => {
    if (!activeTemplate) return;
    if (activeTemplate.max_companies === 1) {
      onChangeConfig({ ...draftConfig, company_ids: [cid] });
      return;
    }
    const curr = new Set(draftConfig.company_ids ?? []);
    if (curr.has(cid)) {
      if (curr.size <= activeTemplate.min_companies) return;
      curr.delete(cid);
    } else {
      curr.add(cid);
    }
    onChangeConfig({ ...draftConfig, company_ids: Array.from(curr) });
  };

  const toggleSection = (key: ReportSectionKeyLiteral) => {
    const curr = new Set(draftConfig.selected_sections ?? []);
    if (curr.has(key)) {
      if (curr.size <= 1) return;
      curr.delete(key);
    } else {
      curr.add(key);
    }
    onChangeConfig({
      ...draftConfig,
      selected_sections: Array.from(curr) as ReportSectionKeyLiteral[],
    });
  };

  const mergedHistory = [
    ...sessionHistory,
    ...bundledArtifacts.filter(
      (b) => !sessionHistory.some((s) => s.report_id === b.report_id),
    ),
  ];

  const comparisonChoices = configOptions.periods.filter(
    (p) => p.period_id < draftConfig.reporting_period,
  );

  return (
    <Card className="no-print border-[#E2E8F0]">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BookOpenCheck className="size-4 text-[#1D4ED8]" />
            <CardTitle className="text-sm">
              {publicDemo ? "Public report examples" : "Report Studio Configurator & Presets"}
            </CardTitle>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={configOptions.rag_ready ? "success" : "warning"}>
              RAG: {configOptions.rag_mode}
            </Badge>
            <Badge variant={configOptions.llm_enabled ? "primary" : "default"}>
              LLM: {configOptions.llm_enabled ? configOptions.configured_provider : "Deterministic Only"}
            </Badge>
          </div>
        </div>
        <CardDescription className="text-xs">
          {publicDemo
            ? "Open a bundled example in strict licensing or synthetic demonstration mode. Custom report generation is active in local research and owner_full_data deployments."
            : "Open a bundled report or generate a report from financial observations and document evidence."}
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4">
        {/* Bundled & Session Artifacts Strip */}
        {mergedHistory.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold tracking-wider text-[#475569] uppercase">
              Bundled Deliverables &amp; Session Reports ({mergedHistory.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {mergedHistory.map((item) => {
                const isActive = item.report_id === activeReportId;
                return (
                  <Button
                    key={item.report_id}
                    variant={isActive ? "default" : "outline"}
                    size="xs"
                    onClick={() => onSelectArtifactId(item.report_id)}
                    className="h-auto gap-1.5 py-1 text-[11px]"
                  >
                    <span>{item.report_title}</span>
                    <span className="font-mono text-[10px] opacity-80">
                      {item.reporting_period}
                    </span>
                  </Button>
                );
              })}
            </div>
          </div>
        ) : publicDemo ? (
          <p className="text-xs text-slate-600">This public snapshot has no bundled reports for the selected industry.</p>
        ) : null}

        {!publicDemo && (
        <>
        {/* Builder Controls Grid */}
        <div className="grid gap-3 border-t border-[#E2E8F0] pt-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="space-y-1 lg:col-span-2">
            <label htmlFor="report-type-select" className="text-[11px] font-medium text-[#475569]">
              Report Template
            </label>
            <Select
              value={draftConfig.report_type}
              onValueChange={(v) => handleReportTypeChange(v as ReportTypeLiteral)}
            >
              <SelectTrigger id="report-type-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {templates.map((t) => (
                  <SelectItem key={t.report_type} value={t.report_type}>
                    {t.title} {t.is_flagship ? "(Flagship)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <label htmlFor="report-period-select" className="text-[11px] font-medium text-[#475569]">
              Reporting Quarter
            </label>
            <Select
              value={draftConfig.reporting_period}
              onValueChange={(v) => {
                const validComp =
                  draftConfig.comparison_period && draftConfig.comparison_period < v
                    ? draftConfig.comparison_period
                    : configOptions.periods.filter((p) => p.period_id < v).slice(-1)[0]
                        ?.period_id ?? null;
                onChangeConfig({
                  ...draftConfig,
                  reporting_period: v,
                  comparison_period: validComp,
                });
              }}
            >
              <SelectTrigger id="report-period-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {configOptions.periods.map((p) => (
                  <SelectItem key={p.period_id} value={p.period_id}>
                    {p.period_id} ({p.fiscal_period_code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <label htmlFor="comparison-period-select" className="text-[11px] font-medium text-[#475569]">
              Comparison Quarter
            </label>
            <Select
              value={draftConfig.comparison_period ?? "__none__"}
              onValueChange={(v) =>
                onChangeConfig({
                  ...draftConfig,
                  comparison_period: v === "__none__" ? null : v,
                })
              }
            >
              <SelectTrigger id="comparison-period-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">None</SelectItem>
                {comparisonChoices.map((p) => (
                  <SelectItem key={p.period_id} value={p.period_id}>
                    {p.period_id} ({p.fiscal_period_code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <label htmlFor="report-scope-select" className="text-[11px] font-medium text-[#475569]">
              Scope Perimeter
            </label>
            <Select
              value={draftConfig.reporting_scope}
              onValueChange={(v) => onChangeConfig({ ...draftConfig, reporting_scope: v })}
            >
              <SelectTrigger id="report-scope-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {configOptions.scope_groups.map((s) => (
                  <SelectItem key={s.scope_group} value={s.scope_group}>
                    {s.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        {/* Companies + Depth + Synthesis + Section Toggles */}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-[#475569]">
              Companies ({activeTemplate?.min_companies === activeTemplate?.max_companies
                ? `Exactly ${activeTemplate?.min_companies}`
                : `${activeTemplate?.min_companies}+ peers`})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {configOptions.companies.map((c) => {
                const selected = (draftConfig.company_ids ?? []).includes(c.company_id);
                return (
                  <Button
                    key={c.company_id}
                    type="button"
                    variant={selected ? "default" : "outline"}
                    size="xs"
                    onClick={() => toggleCompany(c.company_id)}
                  >
                    {c.company_name}
                  </Button>
                );
              })}
            </div>
          </div>

          <div className="space-y-1">
            <label htmlFor="depth-select" className="text-[11px] font-medium text-[#475569]">
              Research Depth
            </label>
            <Select
              value={draftConfig.research_depth}
              onValueChange={(v) => handleDepthChange(v as ResearchDepthLiteral)}
            >
              <SelectTrigger id="depth-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="executive">Executive Briefing</SelectItem>
                <SelectItem value="standard">Standard Institutional</SelectItem>
                <SelectItem value="deep_dive">Deep Dive Analysis</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <label htmlFor="synthesis-select" className="text-[11px] font-medium text-[#475569]">
              Synthesis Mode
            </label>
            <Select
              value={draftConfig.synthesis_mode}
              onValueChange={(v) =>
                onChangeConfig({ ...draftConfig, synthesis_mode: v as SynthesisModeLiteral })
              }
            >
              <SelectTrigger id="synthesis-select" className="h-8 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="deterministic">Deterministic (Zero-LLM)</SelectItem>
                <SelectItem value="ai_assisted">AI-Assisted (Verified + Fallback)</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="flex items-end justify-between gap-2">
            <label className="flex cursor-pointer items-center gap-2 rounded border border-[#E2E8F0] px-2.5 py-1.5 text-xs">
              <input
                type="checkbox"
                checked={draftConfig.include_rag_evidence ?? true}
                onChange={(e) =>
                  onChangeConfig({ ...draftConfig, include_rag_evidence: e.target.checked })
                }
              />
              <span>Include RAG</span>
            </label>
            <Button
              type="button"
              onClick={onGenerate}
              disabled={isGenerating}
              className="gap-1.5 text-xs"
            >
              {draftConfig.synthesis_mode === "ai_assisted" ? (
                <Sparkles className="size-3.5" />
              ) : (
                <Play className="size-3.5" />
              )}
              {isGenerating ? "Generating..." : "Generate Report"}
            </Button>
          </div>
        </div>

        {/* Supported Sections Checklist */}
        <div className="space-y-1.5 border-t border-[#E2E8F0] pt-3">
          <div className="text-[11px] font-medium text-[#475569]">
            Report Sections Included ({(draftConfig.selected_sections ?? []).length}/
            {(activeTemplate?.supported_sections ?? []).length})
          </div>
          <div className="flex flex-wrap gap-1.5">
            {(activeTemplate?.supported_sections ?? []).map((secKey) => {
              const meta = configOptions.sections.find((s) => s.section_key === secKey);
              const checked = (draftConfig.selected_sections ?? []).includes(secKey);
              return (
                <button
                  key={secKey}
                  type="button"
                  onClick={() => toggleSection(secKey)}
                  className={`cursor-pointer rounded border px-2 py-1 text-[11px] transition-colors ${
                    checked
                      ? "border-blue-300 bg-blue-50 font-medium text-[#1E3A8A]"
                      : "border-[#E2E8F0] bg-white text-[#64748B] hover:bg-slate-50"
                  }`}
                >
                  {meta ? `${meta.order}. ${meta.title}` : secKey}
                </button>
              );
            })}
          </div>
        </div>

        {generateError ? (
          <div
            role="alert"
            className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
          >
            {generateError}
          </div>
        ) : null}
        </>
        )}
      </CardContent>
    </Card>
  );
}
