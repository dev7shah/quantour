"""Unit tests for reproducible document downloading, caching, and PDF staging."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

from quantour.core.ingestion import (
    DocumentDownloader,
    compute_sha256,
    extract_pdf_to_staging,
    write_manifest_files,
)
from quantour.core.models import SourceSpec


class _FakeResponse:
    def __init__(self, status_code: int, payload: bytes) -> None:
        self.status_code = status_code
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return None

    def iter_content(self, chunk_size: int = 65536):
        yield self._payload


def test_downloader_caches_existing_valid_pdf(tmp_path: Path, sample_pdf: Path, sample_source: SourceSpec) -> None:
    raw_dir = tmp_path / "raw"
    target = raw_dir / sample_source.local_relative_path  # type: ignore[operator]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(sample_pdf.read_bytes())

    mock_session = MagicMock()
    dl = DocumentDownloader(raw_dir, request_delay_seconds=0, session=mock_session)
    rec = dl.download_source(sample_source)

    assert rec.download_status == "cached"
    assert rec.page_count == 2
    assert rec.sha256_checksum == compute_sha256(target)
    mock_session.get.assert_not_called()


def test_downloader_retries_transient_503_and_stops_on_403(tmp_path: Path, sample_pdf: Path, sample_source: SourceSpec) -> None:
    pdf_bytes = sample_pdf.read_bytes()
    mock_session = MagicMock()
    mock_session.headers = {}
    mock_session.get.side_effect = [
        _FakeResponse(503, b"Service Unavailable"),
        _FakeResponse(200, pdf_bytes),
    ]

    dl = DocumentDownloader(
        tmp_path / "raw",
        max_retries=2,
        backoff_base_seconds=0.0,
        request_delay_seconds=0.0,
        session=mock_session,
    )
    rec = dl.download_source(sample_source)
    assert rec.download_status == "downloaded"
    assert rec.http_status == 200
    assert rec.page_count == 2

    # 403 must be respected immediately without retries.
    mock_session.reset_mock()
    mock_session.get.side_effect = [_FakeResponse(403, b"Forbidden")]
    rec_blocked = dl.download_source(sample_source, force=True)
    assert rec_blocked.download_status == "blocked"
    assert rec_blocked.http_status == 403
    assert mock_session.get.call_count == 1


def test_downloader_handles_not_published_and_staging_extraction(tmp_path: Path, sample_pdf: Path) -> None:
    pending_src = SourceSpec(
        source_id="trai_pending",
        industry_id="telecom",
        company_id=None,
        period_id="2026-Q3",
        source_type="regulator_report",
        publisher="TRAI",
        title="Pending report",
        document_url=None,
        landing_page_url="https://www.trai.gov.in",
        publication_date=None,
        local_relative_path=None,
        expected_status="not_published",
        notes="Not yet released",
    )
    dl = DocumentDownloader(tmp_path / "raw", request_delay_seconds=0)
    rec = dl.download_source(pending_src)
    assert rec.download_status == "not_published"

    staging_json, pages = extract_pdf_to_staging(
        sample_pdf, "test_sample", tmp_path / "staging", extract_tables=True
    )
    assert len(pages) == 2
    assert pages[0].page_number == 1
    assert "27,397" in pages[0].text
    loaded = json.loads(staging_json.read_text(encoding="utf-8"))
    assert loaded["page_count"] == 2

    json_m, csv_m = write_manifest_files([pending_src], {"trai_pending": rec}, tmp_path / "raw")
    assert json_m.exists() and csv_m.exists()
