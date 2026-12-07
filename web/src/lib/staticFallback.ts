"use client";

import type {
  BankingOverviewResponse,
  DatasetMetadataResponse,
  IndustryListResponse,
  MarketOverviewResponse,
  PeriodListResponse,
} from "./api/types";

export interface StaticOverviewSnapshot {
  snapshot_version: string;
  generated_at: string;
  dataset_version: string;
  deployment_policy?: string;
  policy_selected_by?: string;
  data_origin: string;
  is_synthetic_demo: boolean;
  synthetic_demo_warning?: string | null;
  dataset_meta?: DatasetMetadataResponse | null;
  industries?: IndustryListResponse | null;
  periods?: Record<string, PeriodListResponse>;
  telecom_overview?: MarketOverviewResponse | null;
  banking_overview?: BankingOverviewResponse | null;
}

let cachedSnapshotPromise: Promise<StaticOverviewSnapshot | null> | null = null;

export function loadStaticOverviewSnapshot(): Promise<StaticOverviewSnapshot | null> {
  if (!cachedSnapshotPromise) {
    cachedSnapshotPromise = import("@/data/static_overview_snapshot.json")
      .then((mod) => (mod.default ?? mod) as unknown as StaticOverviewSnapshot)
      .catch(() => null);
  }
  return cachedSnapshotPromise;
}
