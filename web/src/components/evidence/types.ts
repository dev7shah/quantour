import type {
  DiagnosticMessageModel,
  SourceReferenceModel,
} from "@/lib/api/types";

export type EvidenceDrawerTarget =
  | {
      kind: "observation";
      observationId: string;
      title?: string;
    }
  | {
      kind: "slice";
      title: string;
      companyId?: string;
      periodId?: string;
      metricId?: string;
      reportingScope?: string;
      scopeGroup?: string;
      formula?: string;
      methodology?: string;
      diagnostics?: DiagnosticMessageModel[];
      limitations?: string[];
    }
  | {
      kind: "sources";
      title: string;
      subtitle?: string;
      formula?: string;
      methodology?: string;
      sources: SourceReferenceModel[];
      diagnostics?: DiagnosticMessageModel[];
      limitations?: string[];
    };

export interface EvidenceDrawerContextValue {
  target: EvidenceDrawerTarget | null;
  isOpen: boolean;
  openEvidence: (target: EvidenceDrawerTarget) => void;
  closeEvidence: () => void;
}
