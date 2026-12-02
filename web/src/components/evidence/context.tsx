"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import type {
  EvidenceDrawerContextValue,
  EvidenceDrawerTarget,
} from "./types";

const EvidenceContext = createContext<EvidenceDrawerContextValue | null>(null);

export function EvidenceProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<EvidenceDrawerTarget | null>(null);
  const [isOpen, setIsOpen] = useState(false);

  const openEvidence = useCallback((nextTarget: EvidenceDrawerTarget) => {
    setTarget(nextTarget);
    setIsOpen(true);
  }, []);

  const closeEvidence = useCallback(() => {
    setIsOpen(false);
  }, []);

  const value = useMemo<EvidenceDrawerContextValue>(
    () => ({
      target,
      isOpen,
      openEvidence,
      closeEvidence,
    }),
    [target, isOpen, openEvidence, closeEvidence],
  );

  return (
    <EvidenceContext.Provider value={value}>
      {children}
    </EvidenceContext.Provider>
  );
}

export function useEvidenceDrawer(): EvidenceDrawerContextValue {
  const ctx = useContext(EvidenceContext);
  if (!ctx) {
    throw new Error(
      "useEvidenceDrawer must be used inside <EvidenceProvider>.",
    );
  }
  return ctx;
}
