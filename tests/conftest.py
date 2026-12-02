"""Shared pytest fixtures for Quantour core and adapter unit tests."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pymupdf as fitz
import pytest

from quantour.core.models import (
    CompanySpec,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)


@pytest.fixture()
def sample_industry() -> IndustrySpec:
    return IndustrySpec(
        industry_id="telecom",
        industry_name="Indian Telecommunications",
        description="Test industry",
        default_currency="INR",
    )


@pytest.fixture()
def sample_company() -> CompanySpec:
    return CompanySpec(
        company_id="airtel",
        industry_id="telecom",
        company_name="Bharti Airtel",
        legal_entity_name="Bharti Airtel Limited",
        ticker="BHARTIARTL.NS",
        exchange="NSE/BSE",
        parent_company="Bharti Airtel Limited",
        reporting_fiscal_start_month=4,
        default_reporting_scope="india_mobile",
    )


@pytest.fixture()
def sample_period() -> PeriodSpec:
    return PeriodSpec(
        period_id="2025-Q2",
        fiscal_period_code="Q1_FY26",
        fiscal_year="FY26",
        period_label="Apr-Jun 2025 (Q1 FY26)",
        period_start_date=date(2025, 4, 1),
        period_end_date=date(2025, 6, 30),
        duration_days=91,
    )


@pytest.fixture()
def sample_metrics() -> list[MetricSpec]:
    return [
        MetricSpec(
            metric_id="revenue",
            industry_id="telecom",
            metric_name="Operating Revenue",
            category="financial",
            canonical_unit="INR_CRORE",
            aggregation_method="flow_sum",
            comparability_notes="India mobile revenue",
            expected_min=0.0,
            expected_max=200000.0,
        ),
        MetricSpec(
            metric_id="ebitda_margin",
            industry_id="telecom",
            metric_name="EBITDA Margin",
            category="financial",
            canonical_unit="PERCENT",
            aggregation_method="ratio",
            comparability_notes="EBITDA / Revenue",
            expected_min=0.0,
            expected_max=100.0,
        ),
    ]


@pytest.fixture()
def sample_source() -> SourceSpec:
    return SourceSpec(
        source_id="test_src_2025_q2",
        industry_id="telecom",
        company_id="airtel",
        period_id="2025-Q2",
        source_type="investor_presentation",
        publisher="Bharti Airtel Limited",
        title="Test IR Pack",
        document_url="https://example.com/ir_pack.pdf",
        landing_page_url="https://example.com/ir",
        publication_date=date(2025, 8, 5),
        local_relative_path="telecom/airtel/test_ir_pack.pdf",
    )


@pytest.fixture()
def sample_pdf(tmp_path: Path) -> Path:
    """Create a deterministic two-page PDF in tmp_path using PyMuPDF."""
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Bharti Airtel Q1 FY26 Quarterly Report\nMobile Services India Revenue: 27,397 Cr")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Customer ARPU: Rs. 250\nEBITDA Margin: 59.4%")
    doc.save(pdf_path)
    doc.close()
    return pdf_path


def make_observation(**overrides: object) -> ObservationRecord:
    defaults: dict[str, object] = {
        "observation_id": "airtel_2025-Q2_revenue_india_mobile_abc123",
        "industry_id": "telecom",
        "company_id": "airtel",
        "period_id": "2025-Q2",
        "metric_id": "revenue",
        "source_id": "test_src_2025_q2",
        "raw_value": "27,397",
        "raw_unit": "INR_CRORE",
        "canonical_value": 27397.0,
        "canonical_unit": "INR_CRORE",
        "reporting_scope": "india_mobile",
        "scope_group": "india_operator_reported",
        "accounting_standard": "Ind AS 116",
        "extraction_method": "automated_pdf_table",
        "source_page_number": 1,
        "evidence_snippet": "Mobile Services India Revenue 27,397",
        "confidence_score": 0.95,
        "review_status": "verified",
        "review_reason": "",
    }
    defaults.update(overrides)
    return ObservationRecord(**defaults)  # type: ignore[arg-type]


@pytest.fixture()
def obs_factory():
    return make_observation
