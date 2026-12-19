"""File layout and integrity metadata shared by the public builder and API."""

import hashlib
from pathlib import Path

PUBLIC_DB = Path("quantour_public.duckdb")
PUBLIC_REGULATORY_DB = Path("regulatory_public.duckdb")
PUBLIC_CORPORATE_DB = Path("corporate_public.duckdb")
PUBLIC_RAG_INDEX = Path("rag/index")
PUBLIC_REGULATORY_RAG_INDEX = Path("rag/regulatory_index")
PUBLIC_RAG_PROCESSED = Path("rag/processed")
PUBLIC_OVERVIEWS = Path("static_overview_snapshot.json")
PUBLIC_REPORTS = Path("report_presets.json")
PUBLIC_REPORTS_DIR = Path("reports")
PUBLIC_RAW_DIR = Path("raw")
PUBLIC_EVALUATION_DIR = Path("evaluation")
PUBLIC_BUNDLE_FILES = (
    PUBLIC_DB,
    PUBLIC_RAG_INDEX / "manifest.json",
    PUBLIC_RAG_INDEX / "chunks.jsonl",
    PUBLIC_RAG_INDEX / "chunk_mapping.json",
    PUBLIC_OVERVIEWS,
    PUBLIC_REPORTS,
)


def public_file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
