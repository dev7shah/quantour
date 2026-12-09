"""Retrieval, reranker ablation, resource profiling, and end-to-end RAG evaluation (R6, R11, R12)."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from pathlib import Path
import time
from typing import Any

try:
    import psutil  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - fallback for lean installs
    psutil = None

from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.semantic_catalog import build_semantic_catalog
from quantour.rag.embeddings import EmbeddingConfig, EmbeddingProvider, build_embedding_provider
from quantour.rag.index_store import LoadedRAGIndex, load_index
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievalFilters, RetrievalResult, RetrievedEvidenceChunk

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVAL_DATASET_PATH = _PROJECT_ROOT / "tests" / "data" / "rag_eval_dataset.json"
DEFAULT_INDEX_DIR = _PROJECT_ROOT / "data" / "rag" / "index"
DEFAULT_DB_PATH = _PROJECT_ROOT / "data" / "processed" / "quantour.duckdb"


@dataclass
class RetrievalEvaluationReport:
    """Structured Phase 6 retrieval + end-to-end evaluation summary returned to CLI & docs."""

    dataset_version: str
    index_version: str
    embedding_model_id: str
    total_queries: int
    answerable_queries: int
    abstention_queries: int
    top_k: int
    mode_metrics: dict[str, dict[str, Any]]
    reranker_ablation_delta: dict[str, float]
    end_to_end_rag_summary: dict[str, Any]
    resource_metrics: dict[str, Any]
    per_query_results: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_version": self.dataset_version,
            "index_version": self.index_version,
            "embedding_model_id": self.embedding_model_id,
            "total_queries": self.total_queries,
            "answerable_queries": self.answerable_queries,
            "abstention_queries": self.abstention_queries,
            "top_k": self.top_k,
            "mode_metrics": self.mode_metrics,
            "reranker_ablation_delta": self.reranker_ablation_delta,
            "end_to_end_rag_summary": self.end_to_end_rag_summary,
            "resource_metrics": self.resource_metrics,
            "per_query_results": self.per_query_results,
        }


def _chunk_matches_ground_truth(chunk: RetrievedEvidenceChunk, case: dict[str, Any]) -> bool:
    """Return True when a retrieved passage hits verified chunk ID or exact source+page+terms."""
    rel_chunks = set(case.get("relevant_chunk_ids") or [])
    if chunk.chunk_id in rel_chunks:
        return True

    rel_sources = set(case.get("relevant_source_ids") or [])
    rel_pages = set(case.get("relevant_pages") or [])
    req_terms = [t.lower() for t in (case.get("required_evidence_terms") or []) if t]
    if chunk.source_id not in rel_sources:
        return False
    if rel_pages and not (set(chunk.page_numbers) & rel_pages):
        return False
    if req_terms:
        low_text = chunk.text.lower()
        return any(term in low_text for term in req_terms)
    return True


def _source_page_hit(chunk: RetrievedEvidenceChunk, case: dict[str, Any]) -> bool:
    rel_sources = set(case.get("relevant_source_ids") or [])
    rel_pages = set(case.get("relevant_pages") or [])
    if chunk.source_id not in rel_sources:
        return False
    if not rel_pages:
        return True
    return bool(set(chunk.page_numbers) & rel_pages)


def _evaluate_single_mode(
    *,
    mode_label: str,
    retrieve_mode: str,
    use_reranker: bool,
    retriever: HybridRetriever,
    cases: list[dict[str, Any]],
    top_k: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    recalls: list[float] = []
    precisions: list[float] = []
    mrrs: list[float] = []
    source_page_hits: list[float] = []
    abstention_correct: list[float] = []
    latencies_ms: list[float] = []
    rows: list[dict[str, Any]] = []

    for case in cases:
        raw_filters = case.get("explicit_filters")
        explicit_filters = RetrievalFilters.model_validate(raw_filters) if raw_filters else None
        t0 = time.perf_counter()
        res: RetrievalResult = retriever.retrieve(
            case["query"],
            filters=explicit_filters,
            mode=retrieve_mode,
            top_k=top_k,
            use_reranker=use_reranker,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        latencies_ms.append(elapsed_ms)

        expected_abstain = bool(case.get("expected_abstain", False))
        if expected_abstain:
            ok = bool(res.insufficient_evidence)
            abstention_correct.append(1.0 if ok else 0.0)
            rows.append(
                {
                    "mode": mode_label,
                    "query_id": case["query_id"],
                    "category": case["category"],
                    "expected_abstain": True,
                    "insufficient_evidence": res.insufficient_evidence,
                    "abstention_ok": ok,
                    "latency_ms": elapsed_ms,
                }
            )
            continue

        rel_chunks = set(case.get("relevant_chunk_ids") or [])
        hits = [(_chunk_matches_ground_truth(ev, case), ev) for ev in res.evidence]
        relevant_returned = sum(1 for matched, _ in hits if matched)
        denom_rel = max(1, len(rel_chunks)) if rel_chunks else 1

        # Cap recall@k at 1.0 even when an adjacent sibling chunk also carries verified proof
        recall = min(1.0, relevant_returned / denom_rel) if relevant_returned > 0 else 0.0
        precision = relevant_returned / max(1, top_k)
        first_rank = next((idx for idx, (matched, _) in enumerate(hits, 1) if matched), None)
        mrr = (1.0 / first_rank) if first_rank is not None else 0.0
        sp_hit = 1.0 if any(_source_page_hit(ev, case) for ev in res.evidence) else 0.0

        recalls.append(recall)
        precisions.append(precision)
        mrrs.append(mrr)
        source_page_hits.append(sp_hit)
        # Positive query should NOT falsely abstain
        abstention_correct.append(0.0 if res.insufficient_evidence else 1.0)

        rows.append(
            {
                "mode": mode_label,
                "query_id": case["query_id"],
                "category": case["category"],
                "expected_abstain": False,
                "insufficient_evidence": res.insufficient_evidence,
                "recall_at_k": round(recall, 4),
                "precision_at_k": round(precision, 4),
                "mrr": round(mrr, 4),
                "source_page_hit": sp_hit,
                "top_citations": [f"{e.source_id}:{e.page_range_label}" for e in res.evidence[:3]],
                "latency_ms": elapsed_ms,
            }
        )

    sorted_lat = sorted(latencies_ms)
    p95_idx = min(len(sorted_lat) - 1, max(0, int(round(0.95 * (len(sorted_lat) - 1))))) if sorted_lat else 0
    summary = {
        "recall_at_k": round(sum(recalls) / max(1, len(recalls)), 4),
        "precision_at_k": round(sum(precisions) / max(1, len(precisions)), 4),
        "mrr": round(sum(mrrs) / max(1, len(mrrs)), 4),
        "source_page_hit_rate": round(sum(source_page_hits) / max(1, len(source_page_hits)), 4),
        "abstention_accuracy": round(sum(abstention_correct) / max(1, len(abstention_correct)), 4),
        "mean_latency_ms": round(sum(latencies_ms) / max(1, len(latencies_ms)), 3),
        "p95_latency_ms": sorted_lat[p95_idx] if sorted_lat else 0.0,
    }
    return summary, rows


def _evaluate_end_to_end_analyst(
    *,
    cases: list[dict[str, Any]],
    retriever: HybridRetriever,
    db_path: Path,
    top_k: int,
) -> dict[str, Any]:
    """Run real AnalystOrchestrator over representative qualitative, hybrid SQL+RAG, and negative cases."""
    selected_ids = {
        "rag_q01_airtel_indus_consolidation",
        "rag_q02_airtel_a2p_spam",
        "rag_q10_jio_5g_world_largest",
        "rag_q14_ril_jpl_listing_2026_q3",
        "rag_q15_vi_agr_equity_turnaround",
        "rag_q17_vi_2026_q3_mda_ebitda",
        "rag_q19_trai_m2m_connections",
        "rag_q21_abstain_bsnl",
        "rag_q23_trai_q3_qpir_license_fee",
        "rag_q26_abstain_out_of_domain_hdfc",
    }
    subset = [c for c in cases if c["query_id"] in selected_ids]
    orchestrator = AnalystOrchestrator(rag_retriever=retriever, rag_top_k=top_k)

    details: list[dict[str, Any]] = []
    status_ok = 0
    citation_grounding_ok = 0
    verification_ok = 0
    cited_answer_hits: list[bool] = []

    for case in subset:
        resp = orchestrator.answer(case["query"], db_path=db_path, allow_llm_synthesis=False)
        exp_abstain = bool(case.get("expected_abstain", False))
        returned_chunk_ids = {str(e.get("chunk_id")) for e in resp.retrieved_evidence}
        valid_cites = all(str(c.get("chunk_id")) in returned_chunk_ids for c in resp.citations)

        # Evaluate passages cited in the answer itself against the annotated evidence.
        # The complete list of retrieved candidates may contain unused passages.
        if not exp_abstain:
            disclosure_text = " ".join((resp.answer_sections or {}).get("qualitative_disclosures", []))
            inline_ids = set(re.findall(r"\[(DOC-\d+)\]", disclosure_text))
            cited_answer_hits.append(any(
                item["citation_id"] in inline_ids
                and _chunk_matches_ground_truth(RetrievedEvidenceChunk.model_validate(item), case)
                for item in resp.retrieved_evidence
            ))

        if exp_abstain:
            st_match = resp.status in {"abstained", "needs_clarification"}
            cite_ok = valid_cites
        else:
            st_match = resp.status == "answered" and len(resp.retrieved_evidence) > 0 and len(resp.citations) > 0
            cite_ok = valid_cites and len(resp.citations) > 0

        ver_passed = bool(resp.llm_telemetry.verification_passed)
        if st_match:
            status_ok += 1
        if cite_ok:
            citation_grounding_ok += 1
        if ver_passed:
            verification_ok += 1

        details.append(
            {
                "query_id": case["query_id"],
                "expected_route": case.get("analyst_route"),
                "resolved_intent": resp.resolved_intent,
                "status": resp.status,
                "status_ok": st_match,
                "citation_count": len(resp.citations),
                "evidence_count": len(resp.retrieved_evidence),
                "citations_grounded": cite_ok,
                "verification_passed": ver_passed,
                "has_sections": resp.answer_sections is not None,
                "row_count": resp.row_count,
                "execution_ms": resp.execution_ms,
            }
        )

    n = max(1, len(subset))
    return {
        "evaluated_queries": len(subset),
        "status_accuracy": round(status_ok / n, 4),
        "cited_answer_evidence_hit_rate": round(sum(cited_answer_hits) / max(1, len(cited_answer_hits)), 4),
        "citation_grounding_rate": round(citation_grounding_ok / n, 4),
        "verification_pass_rate": round(verification_ok / n, 4),
        "cases": details,
    }


def _collect_resource_metrics(
    *,
    index_dir: Path,
    loaded: LoadedRAGIndex,
    provider: EmbeddingProvider | None,
    retriever: HybridRetriever,
) -> dict[str, Any]:
    if psutil is not None:
        proc = psutil.Process()
        rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    else:
        import resource
        rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_mb = round(float(rss_kb) / 1024.0, 2)
    artifact_bytes = {
        name: (index_dir / name).stat().st_size
        for name in ("chunks.jsonl", "chunk_mapping.json", "faiss.index", "manifest.json")
        if (index_dir / name).exists()
    }
    sample_q = "Bharti Airtel 2026-Q3 A2P termination charge spam deterrence"
    warm_times: dict[str, float] = {}
    for m in ("bm25_only", "vector_only", "hybrid"):
        if m != "bm25_only" and (provider is None or not loaded.vector_ready):
            continue
        t0 = time.perf_counter()
        retriever.retrieve(sample_q, mode=m, top_k=6)
        warm_times[f"{m}_warm_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

    return {
        "process_rss_mb": rss_mb,
        "indexed_chunks": len(loaded.chunks),
        "embedding_model_id": loaded.manifest.embedding_model_id,
        "embedding_dimension": loaded.manifest.embedding_dimension,
        "artifact_sizes_mb": {k: round(v / (1024 * 1024), 3) for k, v in artifact_bytes.items()},
        "total_index_disk_mb": round(sum(artifact_bytes.values()) / (1024 * 1024), 3),
        "warm_query_latencies_ms": warm_times,
    }


def run_retrieval_evaluation(
    *,
    dataset_path: str | Path = DEFAULT_EVAL_DATASET_PATH,
    index_dir: str | Path = DEFAULT_INDEX_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
    top_k: int = 5,
    embedding_device: str = "cpu",
    include_end_to_end: bool = True,
) -> RetrievalEvaluationReport:
    """Evaluate BM25, Vector, Hybrid RRF, and Hybrid+Rerank over annotated telecom queries."""
    ds_raw = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(ds_raw.get("queries") or [])
    idx_dir = Path(index_dir)
    db_p = Path(db_path)

    loaded = load_index(idx_dir, db_path=db_p, strict_compatibility=False)
    catalog = build_semantic_catalog(db_path=db_p)

    provider: EmbeddingProvider | None = None
    if loaded.vector_ready and loaded.manifest.embedding_model_id not in {"", "disabled"}:
        model_id = loaded.manifest.embedding_model_id
        backend = "hashing" if model_id == "quantour-hash-384-v1" else "sentence_transformers"
        provider = build_embedding_provider(
            EmbeddingConfig(
                backend=backend,  # type: ignore[arg-type]
                model_id=model_id,
                device=embedding_device,  # type: ignore[arg-type]
            )
        )
        # Warm up dense model once before timing individual modes so timings isolate query latency
        if provider.is_available():
            _ = provider.embed_query("warm up telecom query")

    retriever = HybridRetriever(loaded, embedding_provider=provider, catalog=catalog)

    modes: list[tuple[str, str, bool]] = [
        ("bm25_only", "bm25_only", False),
        ("vector_only", "vector_only", False),
        ("hybrid", "hybrid", False),
        ("hybrid_rerank", "hybrid", True),
    ]
    mode_metrics: dict[str, dict[str, Any]] = {}
    all_rows: list[dict[str, Any]] = []
    for label, mode_arg, rerank_flag in modes:
        if mode_arg in {"vector_only", "hybrid"} and (provider is None or not loaded.vector_ready):
            continue
        summary, rows = _evaluate_single_mode(
            mode_label=label,
            retrieve_mode=mode_arg,
            use_reranker=rerank_flag,
            retriever=retriever,
            cases=cases,
            top_k=top_k,
        )
        mode_metrics[label] = summary
        all_rows.extend(rows)

    rerank_delta: dict[str, float] = {}
    if "hybrid" in mode_metrics and "hybrid_rerank" in mode_metrics:
        base = mode_metrics["hybrid"]
        rr = mode_metrics["hybrid_rerank"]
        rerank_delta = {
            "recall_at_k_delta": round(rr["recall_at_k"] - base["recall_at_k"], 4),
            "precision_at_k_delta": round(rr["precision_at_k"] - base["precision_at_k"], 4),
            "mrr_delta": round(rr["mrr"] - base["mrr"], 4),
        }

    e2e_summary = (
        _evaluate_end_to_end_analyst(
            cases=cases,
            retriever=retriever,
            db_path=db_p,
            top_k=top_k,
        )
        if include_end_to_end
        else {}
    )
    resource_metrics = _collect_resource_metrics(
        index_dir=idx_dir,
        loaded=loaded,
        provider=provider,
        retriever=retriever,
    )

    ans_count = sum(1 for c in cases if not c.get("expected_abstain", False))
    abs_count = sum(1 for c in cases if c.get("expected_abstain", False))

    return RetrievalEvaluationReport(
        dataset_version=str(ds_raw.get("dataset_version", "unknown")),
        index_version=loaded.manifest.index_version,
        embedding_model_id=loaded.manifest.embedding_model_id,
        total_queries=len(cases),
        answerable_queries=ans_count,
        abstention_queries=abs_count,
        top_k=top_k,
        mode_metrics=mode_metrics,
        reranker_ablation_delta=rerank_delta,
        end_to_end_rag_summary=e2e_summary,
        resource_metrics=resource_metrics,
        per_query_results=all_rows,
    )


__all__ = [
    "DEFAULT_EVAL_DATASET_PATH",
    "DEFAULT_INDEX_DIR",
    "RetrievalEvaluationReport",
    "run_retrieval_evaluation",
]
