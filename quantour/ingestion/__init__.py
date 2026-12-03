"""Universal financial ingestion, mapping, reconciliation, and promotion layer."""

from quantour.ingestion.licensing import LicensingAuditReport, audit_repository_licensing, check_deployment_eligibility
from quantour.ingestion.promotion import PromotionResult, approve_observations, promote_observations, reject_observations
from quantour.ingestion.reconciler import ReconciliationResult, reconcile_staged_observations
from quantour.ingestion.registry import CompanyOnboardingConfig, IngestionRegistry, MetricMappingRule, load_ingestion_registry
from quantour.ingestion.staging import IngestionLedger, StageResult, normalise_batch, stage_provider_acquisition, validate_staged_batch

__all__ = [
    "CompanyOnboardingConfig",
    "IngestionLedger",
    "IngestionRegistry",
    "LicensingAuditReport",
    "MetricMappingRule",
    "PromotionResult",
    "ReconciliationResult",
    "StageResult",
    "approve_observations",
    "audit_repository_licensing",
    "check_deployment_eligibility",
    "load_ingestion_registry",
    "normalise_batch",
    "promote_observations",
    "reconcile_staged_observations",
    "reject_observations",
    "stage_provider_acquisition",
    "validate_staged_batch",
]
