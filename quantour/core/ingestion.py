"""Reproducible document ingestion, manifest persistence, and PDF staging.

Key Data Engineering Practices Implemented Here:
1. Idempotent Caching: Existing files verified with `%PDF-` magic bytes and
   SHA-256 checksums are reused rather than re-fetched on every run.
2. Atomic Writes: Downloads stream into a `.part` temporary file and are only
   renamed into `data/raw/` after validation, preventing corrupted partial files.
3. Respectful HTTP Access: Transient failures (429, 5xx, timeouts) use bounded
   exponential backoff; access denials (401, 403, 451) stop immediately without
   spoofing headers or bypassing protections.
4. Page-Level Provenance Staging: PyMuPDF extracts page text and detected tables
   into structured JSON files in `data/staging/` with 1-indexed page numbers.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import time
from typing import Iterable, Sequence
import xml.etree.ElementTree as ET
import zipfile

import pandas as pd
import pymupdf as fitz
import requests

from quantour.core.models import DownloadRecord, SourceSpec, StagedPage

logger = logging.getLogger(__name__)

TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}
RESTRICTED_HTTP_CODES = {401, 403, 451}


def compute_sha256(file_path: Path) -> str:
    """Return the lowercase SHA-256 hex digest for a local file."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def is_valid_pdf(file_path: Path) -> bool:
    """Verify basic PDF integrity using file existence and magic header bytes."""
    if not file_path.exists() or file_path.stat().st_size < 16:
        return False
    with file_path.open("rb") as handle:
        header = handle.read(8)
    return header.startswith(b"%PDF-")


def is_valid_source_file(file_path: Path) -> bool:
    """Verify downloaded artifact integrity by extension (PDF, XBRL XML, XLSX/XLS, CSV/JSON)."""
    if not file_path.exists() or file_path.stat().st_size < 16:
        return False
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        return is_valid_pdf(file_path)
    if ext in {".xml", ".xbrl"}:
        try:
            head = file_path.read_bytes()[:256].decode("utf-8-sig", errors="ignore").lstrip()
            if head.lower().startswith(("<!doctype html", "<html")):
                return False
            ET.parse(file_path)
            return True
        except Exception:
            return False
    if ext == ".xlsx":
        if not zipfile.is_zipfile(file_path):
            return False
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                return any(name.startswith("xl/") for name in zf.namelist())
        except Exception:
            return False
    if ext == ".xls":
        with file_path.open("rb") as handle:
            hdr = handle.read(8)
        return hdr.startswith(b"\xd0\xcf\x11\xe0")
    if ext in {".csv", ".json"}:
        try:
            head = file_path.read_text(encoding="utf-8-sig", errors="strict")[:256].lstrip().lower()
            return bool(head) and not head.startswith(("<!doctype html", "<html"))
        except Exception:
            return False
    return is_valid_pdf(file_path)


def count_pdf_pages(file_path: Path) -> int:
    """Return total page count of a local PDF using PyMuPDF."""
    with fitz.open(file_path) as doc:
        return len(doc)


class DocumentDownloader:
    """Reliable, ethical HTTP document downloader with SHA-256 caching."""

    def __init__(
        self,
        raw_dir: str | Path,
        *,
        user_agent: str = "Quantour/0.1 (Open-Source Industry Research; respectful-client)",
        timeout_seconds: int = 30,
        max_retries: int = 3,
        backoff_base_seconds: float = 1.5,
        request_delay_seconds: float = 0.25,
        session: requests.Session | None = None,
    ) -> None:
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.request_delay_seconds = request_delay_seconds
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent})

    def download_source(
        self,
        source: SourceSpec,
        *,
        force: bool = False,
        offline: bool = False,
    ) -> DownloadRecord:
        """Fetch one source document into `raw_dir`, respecting cache and restrictions."""
        if source.expected_status == "not_published" or not source.document_url:
            return DownloadRecord(
                source_id=source.source_id,
                download_status="not_published",
                error_message=source.notes or "Source document not yet published.",
            )

        if not source.local_relative_path:
            return DownloadRecord(
                source_id=source.source_id,
                download_status="failed",
                error_message="Missing local_relative_path in source manifest.",
            )

        target_path = self.raw_dir / source.local_relative_path
        target_path.parent.mkdir(parents=True, exist_ok=True)

        if not force and is_valid_source_file(target_path):
            checksum = compute_sha256(target_path)
            pages = count_pdf_pages(target_path) if target_path.suffix.lower() == ".pdf" else 1
            logger.info("Cached source verified for %s (%s pages)", source.source_id, pages)
            return DownloadRecord(
                source_id=source.source_id,
                download_status="cached",
                http_status=200,
                local_path=str(target_path),
                sha256_checksum=checksum,
                file_size_bytes=target_path.stat().st_size,
                page_count=pages,
                downloaded_at=datetime.fromtimestamp(target_path.stat().st_mtime, tz=timezone.utc),
            )

        if offline:
            return DownloadRecord(
                source_id=source.source_id,
                download_status="failed",
                error_message="Offline mode enabled and PDF not cached locally.",
            )

        part_path = target_path.with_suffix(target_path.suffix + ".part")
        last_error: str | None = None
        last_status: int | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                if self.request_delay_seconds > 0:
                    time.sleep(self.request_delay_seconds)

                logger.info(
                    "Downloading %s (attempt %s/%s): %s",
                    source.source_id,
                    attempt,
                    self.max_retries,
                    source.document_url,
                )
                req_headers = {"Referer": source.landing_page_url} if source.landing_page_url else None
                with self.session.get(
                    source.document_url,
                    stream=True,
                    timeout=self.timeout_seconds,
                    headers=req_headers,
                ) as response:
                    last_status = response.status_code

                    if response.status_code in RESTRICTED_HTTP_CODES:
                        msg = f"Access restricted by remote host (HTTP {response.status_code})."
                        logger.warning("%s: %s", source.source_id, msg)
                        return DownloadRecord(
                            source_id=source.source_id,
                            download_status="blocked",
                            http_status=response.status_code,
                            error_message=msg,
                        )

                    if response.status_code in TRANSIENT_HTTP_CODES:
                        last_error = f"Transient HTTP {response.status_code}"
                        logger.warning("%s: %s", source.source_id, last_error)
                    elif response.status_code >= 400:
                        msg = f"HTTP error {response.status_code}"
                        logger.error("%s: %s", source.source_id, msg)
                        return DownloadRecord(
                            source_id=source.source_id,
                            download_status="failed",
                            http_status=response.status_code,
                            error_message=msg,
                        )
                    else:
                        with part_path.open("wb") as handle:
                            for chunk in response.iter_content(chunk_size=65536):
                                if chunk:
                                    handle.write(chunk)

                        if not is_valid_source_file(part_path):
                            part_path.unlink(missing_ok=True)
                            msg = "Downloaded payload failed file-format verification (possible HTML gate/error page)."
                            logger.warning("%s: %s", source.source_id, msg)
                            return DownloadRecord(
                                source_id=source.source_id,
                                download_status="blocked",
                                http_status=response.status_code,
                                error_message=msg,
                            )

                        part_path.replace(target_path)
                        checksum = compute_sha256(target_path)
                        pages = count_pdf_pages(target_path) if target_path.suffix.lower() == ".pdf" else 1
                        return DownloadRecord(
                            source_id=source.source_id,
                            download_status="downloaded",
                            http_status=response.status_code,
                            local_path=str(target_path),
                            sha256_checksum=checksum,
                            file_size_bytes=target_path.stat().st_size,
                            page_count=pages,
                            downloaded_at=datetime.now(timezone.utc),
                        )
            except requests.RequestException as exc:
                last_error = str(exc)
                logger.warning("%s attempt %s failed: %s", source.source_id, attempt, exc)
                part_path.unlink(missing_ok=True)

            if attempt < self.max_retries:
                sleep_seconds = self.backoff_base_seconds * (2 ** (attempt - 1))
                time.sleep(sleep_seconds)

        return DownloadRecord(
            source_id=source.source_id,
            download_status="failed",
            http_status=last_status,
            error_message=last_error or "Download failed after retries.",
        )

    def download_all(
        self,
        sources: Sequence[SourceSpec],
        *,
        force: bool = False,
        offline: bool = False,
    ) -> dict[str, DownloadRecord]:
        """Download or verify every source in `sources`, keyed by `source_id`."""
        return {
            source.source_id: self.download_source(source, force=force, offline=offline)
            for source in sources
        }


def extract_pdf_to_staging(
    pdf_path: str | Path,
    source_id: str,
    staging_dir: str | Path,
    *,
    sha256_checksum: str | None = None,
    extract_tables: bool = True,
    table_keywords: Sequence[str] | None = None,
    force: bool = False,
) -> tuple[Path, list[StagedPage]]:
    """Extract page-level text and detected tables from a PDF into `staging_dir`.

    Output format: JSON file containing document metadata, SHA-256 checksum,
    and an ordered list of `StagedPage` dicts with 1-indexed `page_number`.
    Reuses existing staging JSON when checksum matches and `force=False`.
    When `table_keywords` is given, geometric table detection (`find_tables`)
    runs only on pages whose extracted text matches at least one keyword,
    keeping full-corpus staging fast on 200-page regulatory appendices.
    """
    pdf_file = Path(pdf_path)
    out_dir = Path(staging_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{source_id}.json"

    checksum = sha256_checksum or compute_sha256(pdf_file)
    if not force and out_path.exists():
        existing = json.loads(out_path.read_text(encoding="utf-8"))
        if existing.get("sha256_checksum") == checksum:
            pages = [StagedPage(**page_dict) for page_dict in existing.get("pages", [])]
            return out_path, pages

    normalized_keywords = [kw.lower() for kw in table_keywords] if table_keywords else None
    staged_pages: list[StagedPage] = []
    with fitz.open(pdf_file) as doc:
        for page_index, page in enumerate(doc):
            text = page.get_text("text") or ""
            tables: list[list[list[str]]] = []
            should_extract_tables = extract_tables and (
                normalized_keywords is None
                or any(kw in text.lower() for kw in normalized_keywords)
            )
            if should_extract_tables:
                try:
                    found = page.find_tables()
                    for table in found.tables:
                        raw_grid = table.extract()
                        cleaned_grid = [
                            [("" if cell is None else str(cell).strip()) for cell in row]
                            for row in raw_grid
                        ]
                        tables.append(cleaned_grid)
                except Exception as exc:  # pragma: no cover - defensive fallback per page
                    logger.debug("Table detection skipped on %s p.%s: %s", source_id, page_index + 1, exc)

            staged_pages.append(
                StagedPage(
                    source_id=source_id,
                    page_number=page_index + 1,
                    text=text,
                    tables=tables,
                    char_count=len(text),
                    table_count=len(tables),
                )
            )

    payload = {
        "source_id": source_id,
        "pdf_path": str(pdf_file),
        "sha256_checksum": checksum,
        "page_count": len(staged_pages),
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "pages": [asdict(p) for p in staged_pages],
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Staged %s (%s pages) -> %s", source_id, len(staged_pages), out_path)
    return out_path, staged_pages


def write_manifest_files(
    sources: Iterable[SourceSpec],
    download_records: dict[str, DownloadRecord],
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Persist the source manifest and live download metadata as JSON and CSV."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    for src in sources:
        dl = download_records.get(src.source_id)
        rows.append(
            {
                "source_id": src.source_id,
                "industry_id": src.industry_id,
                "company_id": src.company_id or "industry_regulator",
                "period_id": src.period_id,
                "source_type": src.source_type,
                "publisher": src.publisher,
                "title": src.title,
                "document_url": src.document_url,
                "landing_page_url": src.landing_page_url,
                "publication_date": src.publication_date.isoformat() if src.publication_date else None,
                "expected_status": src.expected_status,
                "download_status": dl.download_status if dl else "pending",
                "http_status": dl.http_status if dl else None,
                "local_path": dl.local_path if dl else None,
                "sha256_checksum": dl.sha256_checksum if dl else None,
                "file_size_bytes": dl.file_size_bytes if dl else None,
                "page_count": dl.page_count if dl else None,
                "downloaded_at": dl.downloaded_at.isoformat() if dl and dl.downloaded_at else None,
                "notes": (dl.error_message if dl and dl.error_message else src.notes),
            }
        )

    json_path = out_dir / "source_manifest.json"
    csv_path = out_dir / "source_manifest.csv"
    current_industries = {str(r["industry_id"]) for r in rows}
    merged_rows = list(rows)
    if json_path.exists() and current_industries:
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(existing, list):
                kept = [
                    r for r in existing
                    if isinstance(r, dict) and r.get("industry_id") not in current_industries
                ]
                merged_rows = sorted(
                    [*kept, *rows],
                    key=lambda r: (
                        str(r.get("industry_id", "")),
                        str(r.get("period_id", "")),
                        str(r.get("company_id", "")),
                        str(r.get("source_id", "")),
                    ),
                )
        except Exception:
            merged_rows = rows

    json_path.write_text(json.dumps(merged_rows, indent=2), encoding="utf-8")
    pd.DataFrame(merged_rows).to_csv(csv_path, index=False)
    return json_path, csv_path
