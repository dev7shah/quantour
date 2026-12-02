"""Base interface for pluggable Quantour industry adapters.

Future industries (banking, IT services, retail) implement this lightweight
protocol so `quantour.core` can ingest, validate, and store their data without
any industry-specific branching in the core engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)


class IndustryAdapter(Protocol):
    """Contract every industry vertical adapter must fulfill."""

    industry_id: str

    def get_industry(self) -> IndustrySpec: ...

    def get_companies(self) -> list[CompanySpec]: ...

    def get_periods(self) -> list[PeriodSpec]: ...

    def get_metrics(self) -> list[MetricSpec]: ...

    def get_sources(self) -> list[SourceSpec]: ...

    def extract_observations(
        self,
        sources: list[SourceSpec],
        download_records: dict[str, DownloadRecord],
        staging_dir: Path,
    ) -> list[ObservationRecord]: ...
