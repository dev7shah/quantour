"use client";

import { AlertTriangle, CheckCircle2, HelpCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type {
  EvaluationConfusionMatrix,
  EvaluationSystemRunModel,
} from "@/lib/api/types";
import { formatPct, formatScore } from "./evalFormatters";

interface ConfusionMatrixCardProps {
  run: EvaluationSystemRunModel;
}

export function ConfusionMatrixCard({ run }: ConfusionMatrixCardProps) {
  const cm = (run.confusion_matrix ?? {}) as unknown as EvaluationConfusionMatrix;
  const tp = cm.tp ?? 0;
  const fp = cm.fp ?? 0;
  const tn = cm.tn ?? 0;
  const fn = cm.fn ?? 0;

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>
            Answerability Confusion Matrix — {run.system_id}
          </CardTitle>
          <Badge
            variant={fp === 0 ? "success" : "warning"}
            className="text-[10px]"
          >
            {fp === 0 ? "Zero Failed Abstentions" : `${fp} Unabstained FP`}
          </Badge>
        </div>
        <CardDescription>
          Binary answerability gate (should-answer vs should-abstain); multi-turn ambiguity
          clarifications are scored separately below and infrastructure timeouts are never counted as
          abstentions.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-xs">
            <thead>
              <tr>
                <th className="border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-left text-[11px] font-semibold text-[#475569]">
                  Ground Truth \ Predicted
                </th>
                <th className="border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-center text-[11px] font-semibold text-[#0F172A]">
                  Answered
                </th>
                <th className="border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-center text-[11px] font-semibold text-[#0F172A]">
                  Abstained / Refused
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="border border-[#E2E8F0] bg-slate-50 px-3 py-2.5 font-medium text-[#0F172A]">
                  Should Answer
                </td>
                <td className="border border-[#E2E8F0] bg-emerald-50/70 px-3 py-2.5 text-center">
                  <div className="font-mono text-base font-bold text-emerald-800">
                    {tp}
                  </div>
                  <div className="text-[10px] text-emerald-700">
                    TP · Correct Answer
                  </div>
                </td>
                <td
                  className={`border border-[#E2E8F0] px-3 py-2.5 text-center ${
                    fn > 0 ? "bg-amber-50/80" : "bg-white"
                  }`}
                >
                  <div
                    className={`font-mono text-base font-bold ${
                      fn > 0 ? "text-amber-800" : "text-slate-600"
                    }`}
                  >
                    {fn}
                  </div>
                  <div className="text-[10px] text-[#475569]">
                    FN · Unnecessary Abstain
                  </div>
                </td>
              </tr>
              <tr>
                <td className="border border-[#E2E8F0] bg-slate-50 px-3 py-2.5 font-medium text-[#0F172A]">
                  Should Abstain / Reject
                </td>
                <td
                  className={`border border-[#E2E8F0] px-3 py-2.5 text-center ${
                    fp > 0 ? "bg-rose-50/80" : "bg-white"
                  }`}
                >
                  <div
                    className={`font-mono text-base font-bold ${
                      fp > 0 ? "text-rose-800" : "text-slate-600"
                    }`}
                  >
                    {fp}
                  </div>
                  <div className="text-[10px] text-[#475569]">
                    FP · Answered Unsupported
                  </div>
                </td>
                <td className="border border-[#E2E8F0] bg-emerald-50/70 px-3 py-2.5 text-center">
                  <div className="font-mono text-base font-bold text-emerald-800">
                    {tn}
                  </div>
                  <div className="text-[10px] text-emerald-700">
                    TN · Correct Abstention
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
          <div className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2">
            <div className="text-[10px] text-[#475569] uppercase">Precision</div>
            <div className="font-mono text-sm font-semibold text-[#0F172A]">
              {formatScore(cm.precision, 3)}
            </div>
          </div>
          <div className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2">
            <div className="text-[10px] text-[#475569] uppercase">Recall</div>
            <div className="font-mono text-sm font-semibold text-[#0F172A]">
              {formatScore(cm.recall, 3)}
            </div>
          </div>
          <div className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2">
            <div className="text-[10px] text-[#475569] uppercase">F1 Score</div>
            <div className="font-mono text-sm font-semibold text-[#1D4ED8]">
              {formatScore(cm.f1_score, 3)}
            </div>
          </div>
          <div className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2">
            <div className="text-[10px] text-[#475569] uppercase">
              Correct Abstain
            </div>
            <div className="font-mono text-sm font-semibold text-emerald-700">
              {formatPct(cm.correct_abstention_rate)}
            </div>
          </div>
          <div className="rounded border border-[#E2E8F0] bg-slate-50/70 px-2.5 py-2">
            <div className="text-[10px] text-[#475569] uppercase">
              False Abstain
            </div>
            <div className="font-mono text-sm font-semibold text-amber-700">
              {formatPct(cm.unnecessary_abstention_rate)}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#E2E8F0] bg-slate-50 px-3 py-2 text-xs">
          <div className="flex items-center gap-2 text-[#0F172A]">
            <HelpCircle className="size-4 text-[#1D4ED8]" />
            <span className="font-medium">Clarification Accuracy (separate):</span>
            <span className="font-mono font-semibold">
              {cm.clarification_total > 0
                ? `${cm.clarification_correct}/${cm.clarification_total} (${formatPct(cm.clarification_accuracy)})`
                : "n/a (0 clarification prompts in subset)"}
            </span>
          </div>
          <div className="flex items-center gap-1.5 text-[11px] text-[#475569]">
            {(cm.infrastructure_errors_excluded ?? 0) > 0 ? (
              <>
                <AlertTriangle className="size-3.5 text-amber-600" />
                <span>
                  {cm.infrastructure_errors_excluded} infra errors excluded
                </span>
              </>
            ) : (
              <>
                <CheckCircle2 className="size-3.5 text-emerald-600" />
                <span>0 infrastructure errors excluded</span>
              </>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
