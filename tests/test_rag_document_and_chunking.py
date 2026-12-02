"""Phase 6 unit and integration tests for R2 document processing and R3 chunking."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pymupdf
import pytest

from quantour.core.models import SourceSpec
from quantour.rag.chunker import (
    ChunkerConfig,
    chunk_document,
    compute_chunk_diff,
    infer_chunk_reporting_scope,
)
from quantour.rag.document_processor import (
    load_processed_documents,
    process_source_document,
    score_page_quality,
)
from quantour.rag.schemas import ExtractedTable, ProcessedDocument, ProcessedPage


def _make_sample_pdf(path: Path, pages_lines: list[tuple[list[str], str, str]]) -> None:
    doc = pymupdf.open()
    for body_lines, header, footer in pages_lines:
        page = doc.new_page()
        page.insert_text((50, 24), header, fontsize=9)
        y = 140
        for line in body_lines:
            page.insert_text((50, y), line, fontsize=10)
            y += 18
        page.insert_text((50, 770), footer, fontsize=9)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()


def test_real_processed_corpus_quality_table_preservation_and_inaccessible_flag() -> None:
    """Processed corpus must reflect real extraction quality, intact tables, and unpublished source gaps."""
    processed_dir = Path("data/rag/processed")
    if not (processed_dir / "telecom").exists():
        pytest.skip("Offline processed corpus has not been built at data/rag/processed/telecom.")

    docs = load_processed_documents(processed_dir, industry_id="telecom")
    by_id = {d.source_id: d for d in docs}
    assert len(docs) == 28
    assert by_id["trai_qpir_2026_q3"].extraction_status == "inaccessible"
    assert by_id["trai_qpir_2026_q3"].page_count == 0
    assert "not_published" in str(by_id["trai_qpir_2026_q3"].diagnostics).lower()

    vi_fin = by_id["vi_bse_fin_2026_q2"]
    noisy_pages = [p.page_number for p in vi_fin.pages if p.quality_status == "ocr_noisy"]
    assert len(noisy_pages) >= 5

    airtel_q3 = by_id["airtel_ir_pack_2026_q3"]
    assert airtel_q3.extraction_status == "extracted"
    assert airtel_q3.sha256_checksum and len(airtel_q3.sha256_checksum) == 64
    assert sum(len(p.tables) for p in airtel_q3.pages) > 0


def test_pdf_extraction_strips_repeated_margins_scores_quality_and_detects_duplicates(
    tmp_path: Path,
) -> None:
    """Multi-page PDF extraction strips repeated boilerplate margins and catches corrupt/duplicate PDFs."""
    pdf_a = tmp_path / "raw" / "test_a.pdf"
    pdf_dup = tmp_path / "raw" / "test_dup.pdf"
    bad_pdf = tmp_path / "raw" / "corrupt.pdf"

    pages_content = [
        (
            [
                "5.1 Strategic Management Commentary",
                "Bharti Airtel expanded FTTH and 5G rollout across 1,669 cities while maintaining prudent capital allocation.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 1 of 6",
        ),
        (
            [
                "5.2 Network Investments and Operations",
                "Smartphone customer base reached 304.6 Mn with strong wireless data consumption momentum.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 2 of 6",
        ),
        (
            [
                "5.3 Enterprise B2B Momentum",
                "Airtel Business maintained leadership in domestic enterprise connectivity and managed services.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 3 of 6",
        ),
        (
            [
                "5.4 Africa Operations Overview",
                "Airtel Africa customer base grew steadily across 14 operating markets.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 4 of 6",
        ),
        (
            [
                "5.5 Cash Flow Discipline",
                "Operating free cash flow supported deleveraging and spectrum liability repayments.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 5 of 6",
        ),
        (
            [
                "5.6 Outlook and Cautionary Statement",
                "Certain statements constitute forward-looking expectations subject to market risks and regulatory conditions.",
            ],
            "Bharti Airtel Investor Relations Header",
            "Page 6 of 6",
        ),
    ]
    _make_sample_pdf(pdf_a, pages_content)
    pdf_dup.write_bytes(pdf_a.read_bytes())
    bad_pdf.write_bytes(b"not a valid pdf header")

    spec_a = SourceSpec(
        source_id="src_a",
        industry_id="telecom",
        company_id="airtel",
        period_id="2026-Q3",
        source_type="investor_presentation",
        publisher="Bharti Airtel",
        title="Test Airtel Pack",
        document_url="https://example.org/a.pdf",
        landing_page_url="https://example.org",
        publication_date=date(2026, 11, 2),
        local_relative_path="test_a.pdf",
    )
    spec_dup = SourceSpec(
        source_id="src_dup",
        industry_id="telecom",
        company_id="airtel",
        period_id="2026-Q3",
        source_type="investor_presentation",
        publisher="Bharti Airtel",
        title="Duplicate Pack",
        document_url="https://example.org/dup.pdf",
        landing_page_url="https://example.org",
        publication_date=date(2026, 11, 2),
        local_relative_path="test_dup.pdf",
    )
    spec_bad = SourceSpec(
        source_id="src_bad",
        industry_id="telecom",
        company_id="vi",
        period_id="2026-Q3",
        source_type="financial_results",
        publisher="Vodafone Idea",
        title="Corrupt PDF",
        document_url="https://example.org/bad.pdf",
        landing_page_url="https://example.org",
        publication_date=None,
        local_relative_path="corrupt.pdf",
    )

    seen_hashes: dict[str, str] = {}
    doc_a = process_source_document(spec_a, raw_dir=tmp_path / "raw", seen_checksums=seen_hashes)
    assert doc_a.extraction_status == "extracted"
    assert doc_a.page_count == 6
    for p in doc_a.pages:
        assert "Bharti Airtel Investor Relations Header" not in p.cleaned_text
        assert p.cleaned_char_count > 30
    assert doc_a.pages[5].is_forward_looking_page is True

    doc_dup = process_source_document(spec_dup, raw_dir=tmp_path / "raw", seen_checksums=seen_hashes)
    assert doc_dup.extraction_status == "duplicate"
    assert doc_dup.duplicate_of_source_id == "src_a"

    doc_bad = process_source_document(spec_bad, raw_dir=tmp_path / "raw", seen_checksums=seen_hashes)
    assert doc_bad.extraction_status == "inaccessible"

    assert score_page_quality("", char_count=0)[0] == "empty"
    assert score_page_quality("Short telecom label here", char_count=24)[0] == "low_text"
    noisy = (
        "Vodafone Idea re ult || ~ ### ^ ^ $ ## 0 0 l l l ~ ~ ^ ^ "
        "chartered accountants mumbai re ult || ~ ### ^ ^ $ ## ~ ~ ^ ^"
    )
    assert score_page_quality(noisy, char_count=len(noisy))[0] == "ocr_noisy"


def test_chunking_preserves_tables_respects_bounds_and_handles_unknown_scope() -> None:
    """Chunking keeps tables intact, obeys max_tokens, tracks unknown scopes, and computes diffs."""
    vi_doc = ProcessedDocument(
        source_id="vi_bse_qr_2026_q3",
        industry_id="telecom",
        company_id="vi",
        company_name="Vodafone Idea Limited",
        period_id="2026-Q3",
        source_type="quarterly_report",
        publisher="Vodafone Idea",
        title="Vi Q2 FY27 Report",
        page_count=1,
        extraction_status="extracted",
        pages=[],
        processed_at=datetime.now(timezone.utc).isoformat(),
    )
    airtel_doc = ProcessedDocument(
        source_id="airtel_ir_pack_2026_q3",
        industry_id="telecom",
        company_id="airtel",
        company_name="Bharti Airtel Limited",
        period_id="2026-Q3",
        source_type="investor_presentation",
        publisher="Bharti Airtel",
        title="Airtel Q2 FY27 Pack",
        page_count=1,
        extraction_status="extracted",
        pages=[],
        processed_at=datetime.now(timezone.utc).isoformat(),
    )

    known_scope, conf = infer_chunk_reporting_scope(
        text="Cash EBITDA excluding Ind AS 116 impact stood at Rs. 2,498 Cr.",
        section_heading="Cash Operating Margin",
        doc=vi_doc,
    )
    assert known_scope == "cash_ebitda_pre_indas116"
    assert conf == "explicit"

    unk_scope, unk_conf = infer_chunk_reporting_scope(
        text="Airtel partnered on digital fraud mitigation and cloud resilience.",
        section_heading="General Corporate Update",
        doc=airtel_doc,
    )
    assert unk_scope == "unknown"
    assert unk_conf == "unknown"

    table = ExtractedTable(
        table_index=0,
        caption="Quarterly Operating Summary",
        headers=["Metric", "Unit", "Q1 FY27", "Q2 FY27"],
        rows=[
            ["Revenue", "Rs Cr", "11689", "11884"],
            ["Cash EBITDA (pre-IndAS 116)", "Rs Cr", "2475", "2498"],
            ["4G/5G Subscribers", "Mn", "129.0", "131.0"],
        ],
        units_hint="Rs. Cr / Mn",
        periods_hint=["Q1 FY27", "Q2 FY27"],
        markdown_text=(
            "| Metric | Unit | Q1 FY27 | Q2 FY27 |\n"
            "| --- | --- | --- | --- |\n"
            "| Revenue | Rs Cr | 11689 | 11884 |\n"
            "| Cash EBITDA (pre-IndAS 116) | Rs Cr | 2475 | 2498 |\n"
            "| 4G/5G Subscribers | Mn | 129.0 | 131.0 |"
        ),
    )

    long_para = " ".join(
        [
            f"Sentence {i}: Vodafone Idea expanded 4G population coverage and deployed Massive MIMO sectors across priority circles."
            for i in range(55)
        ]
    )
    doc = ProcessedDocument(
        source_id="vi_test_doc",
        industry_id="telecom",
        company_id="vi",
        company_name="Vodafone Idea Limited",
        period_id="2026-Q3",
        source_type="quarterly_report",
        publisher="Vodafone Idea",
        title="Vi Synthetic Report",
        publication_date="2026-11-12",
        page_count=1,
        extraction_status="extracted",
        pages=[
            ProcessedPage(
                source_id="vi_test_doc",
                page_number=1,
                raw_char_count=len(long_para),
                cleaned_char_count=len(long_para),
                cleaned_text=long_para,
                section_heading="Operational Highlights",
                tables=[table],
                quality_status="good",
                quality_score=0.95,
                has_management_commentary=True,
            )
        ],
        processed_at=datetime.now(timezone.utc).isoformat(),
    )

    cfg = ChunkerConfig(target_tokens=220, max_tokens=280, min_tokens=50, overlap_tokens=40, tokenizer_mode="heuristic")
    chunks_run1 = chunk_document(doc, config=cfg)
    chunks_run2 = chunk_document(doc, config=cfg)

    assert [c.chunk_id for c in chunks_run1] == [c.chunk_id for c in chunks_run2]
    assert [c.content_hash for c in chunks_run1] == [c.content_hash for c in chunks_run2]

    table_chunks = [c for c in chunks_run1 if c.chunk_type == "table"]
    assert len(table_chunks) == 1
    assert "Units: Rs. Cr / Mn" in table_chunks[0].text
    assert "| Revenue | Rs Cr | 11689 | 11884 |" in table_chunks[0].text
    assert "| 4G/5G Subscribers | Mn | 129.0 | 131.0 |" in table_chunks[0].text

    narrative_chunks = [c for c in chunks_run1 if c.chunk_type != "table"]
    assert len(narrative_chunks) >= 2
    for ch in narrative_chunks:
        assert ch.token_count <= cfg.max_tokens

    # Modify narrative slightly and verify incremental chunk diff reports modified + preserved chunks
    doc_mod = doc.model_copy(deep=True)
    doc_mod.pages[0].cleaned_text = long_para.replace("Sentence 0:", "Sentence 0 UPDATED:")
    chunks_mod = chunk_document(doc_mod, config=cfg)
    diff = compute_chunk_diff(chunks_run1, chunks_mod)
    assert diff.newly_added_or_modified >= 1
    assert diff.reused_unchanged >= 1  # table chunk remains unchanged
