"""Versioned, checksum-verified FAISS + BM25 index store and financial tokenizer (R5)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any

import numpy as np
from pydantic import ValidationError
from rank_bm25 import BM25Okapi

from quantour.core.database import QuantourDatabase
from quantour.ops.concurrency import advisory_file_lock, get_path_lock
from quantour.rag.embeddings import EmbeddingProvider
from quantour.rag.schemas import (
    RAG_SCHEMA_VERSION,
    ChunkerConfig,
    DocumentChunk,
    EmbeddingConfig,
    IndexCompatibilityReport,
    IndexManifest,
)

faiss: Any | None = None


def _has_faiss() -> bool:
    return faiss is not None or importlib.util.find_spec("faiss") is not None


def _get_faiss() -> Any | None:
    """Lazy-import `faiss` only when dense vector indexing or querying is required."""
    global faiss
    if faiss is not None:
        return faiss
    try:
        import faiss as _faiss  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - optional dependency degradation (R11)
        return None
    faiss = _faiss
    return faiss

logger = logging.getLogger(__name__)

_CHUNKS_FILENAME = "chunks.jsonl"
_MAPPING_FILENAME = "chunk_mapping.json"
_FAISS_FILENAME = "faiss.index"
_MANIFEST_FILENAME = "manifest.json"

# Minimal purely grammatical stopwords; deliberately preserves financial verbs,
# nouns, negations, directionals, and comparatives (e.g., not, growth, loss, vs, pre, post).
_MINIMAL_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "also",
        "among",
        "an",
        "and",
        "are",
        "at",
        "be",
        "been",
        "being",
        "between",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "during",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "might",
        "of",
        "on",
        "or",
        "our",
        "shall",
        "she",
        "should",
        "so",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

_TOKEN_PATTERN = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")
_IND_AS_116_RE = re.compile(r"\bind[\s_-]+as[\s_-]+116\b")


class IndexIntegrityError(RuntimeError):
    """Raised when persisted RAG index artifacts fail path, schema, or SHA-256 verification."""


class IndexCompatibilityError(RuntimeError):
    """Raised when a verified RAG index is incompatible with live DuckDB or embedding config."""


def tokenize_financial_text(text: str) -> list[str]:
    """Tokenize financial/telecom disclosures while preserving domain compounds and negations."""
    if not text:
        return []
    normalized = (
        text.replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .lower()
        .strip()
    )
    normalized = _THOUSANDS_COMMA_RE.sub("", normalized)

    tokens: list[str] = []
    for raw_tok in _TOKEN_PATTERN.findall(normalized):
        if raw_tok not in _MINIMAL_STOPWORDS:
            tokens.append(raw_tok)
        if "-" in raw_tok or "_" in raw_tok:
            for part in re.split(r"[-_]+", raw_tok):
                if part and part != raw_tok and part not in _MINIMAL_STOPWORDS:
                    tokens.append(part)

    if _IND_AS_116_RE.search(normalized) and "ind_as_116" not in tokens:
        tokens.append("ind_as_116")

    return tokens


def _resolve_safe_artifact_path(index_dir: Path, filename: str) -> Path:
    """Ensure `filename` resolves strictly within `index_dir` without symlink traversal."""
    if not filename or filename in {".", ".."} or Path(filename).name != filename:
        raise IndexIntegrityError(f"Invalid artifact filename '{filename}'.")
    candidate = index_dir / filename
    if candidate.is_symlink():
        raise IndexIntegrityError(f"Symlink artifact rejected for security: {candidate}")
    resolved_root = index_dir.resolve()
    resolved_candidate = candidate.resolve()
    if resolved_candidate == resolved_root or not resolved_candidate.is_relative_to(resolved_root):
        raise IndexIntegrityError(
            f"Path traversal detected for artifact '{filename}' outside {resolved_root}."
        )
    return resolved_candidate


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.tmp"
    try:
        tmp_path.write_bytes(payload)
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _compute_corpus_hash(chunks: Sequence[DocumentChunk]) -> str:
    digest = hashlib.sha256()
    for chunk in chunks:
        line = f"{chunk.chunk_id}|{chunk.source_id}|{chunk.content_hash}\n"
        digest.update(line.encode("utf-8"))
    return digest.hexdigest()[:16]


def compute_dataset_version(db_path: str | Path, *, db: QuantourDatabase | None = None) -> str:
    """Compute live DuckDB dataset fingerprint via `semantic_catalog._compute_dataset_fingerprint`."""
    from quantour.intelligence.semantic_catalog import _compute_dataset_fingerprint

    path = Path(db_path)
    if db is not None:
        return _compute_dataset_fingerprint(db, path)
    with QuantourDatabase(path, read_only=True) as ro_db:
        return _compute_dataset_fingerprint(ro_db, path)


def _build_bm25(tokenized_corpus: list[list[str]]) -> BM25Okapi | None:
    if not tokenized_corpus:
        return None
    bm25 = BM25Okapi(tokenized_corpus)
    # On tiny 1-2 doc corpora, average_idf can be <= 0 causing negative IDF values.
    # Clamping non-positive IDFs guarantees matching tokens always score > 0 while non-matches remain 0.
    for term, idf_val in list(bm25.idf.items()):
        if idf_val <= 0.0:
            bm25.idf[term] = 1e-4
    return bm25


def _verify_and_read_artifacts(
    index_dir: Path,
) -> tuple[IndexManifest, list[DocumentChunk], dict[str, int], Path | None]:
    """Validate path containment, schema version, SHA-256 checksums, chunks, and ID mapping."""
    if not index_dir.exists() or not index_dir.is_dir():
        raise IndexIntegrityError(f"Index directory does not exist: {index_dir}")

    manifest_path = _resolve_safe_artifact_path(index_dir, _MANIFEST_FILENAME)
    if not manifest_path.is_file():
        raise IndexIntegrityError(f"Missing index manifest: {manifest_path}")

    try:
        manifest = IndexManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        raise IndexIntegrityError(f"Invalid manifest at {manifest_path}: {exc}") from exc

    if manifest.schema_version != RAG_SCHEMA_VERSION:
        raise IndexIntegrityError(
            f"Unsupported index schema_version '{manifest.schema_version}'; expected '{RAG_SCHEMA_VERSION}'."
        )

    chunks_path = _resolve_safe_artifact_path(index_dir, _CHUNKS_FILENAME)
    mapping_path = _resolve_safe_artifact_path(index_dir, _MAPPING_FILENAME)

    required_files: list[tuple[str, Path]] = [
        (_CHUNKS_FILENAME, chunks_path),
        (_MAPPING_FILENAME, mapping_path),
    ]
    faiss_path: Path | None = None
    if manifest.vector_index_available or _FAISS_FILENAME in manifest.artifact_checksums:
        faiss_path = _resolve_safe_artifact_path(index_dir, _FAISS_FILENAME)
        required_files.append((_FAISS_FILENAME, faiss_path))

    for filename, artifact_path in required_files:
        if not artifact_path.is_file():
            raise IndexIntegrityError(f"Missing required index artifact '{filename}': {artifact_path}")
        expected_sha = manifest.artifact_checksums.get(filename)
        if not expected_sha:
            raise IndexIntegrityError(f"Manifest missing SHA-256 checksum for '{filename}'.")
        actual_sha = _sha256_file(artifact_path)
        if actual_sha != expected_sha:
            raise IndexIntegrityError(
                f"SHA-256 mismatch for '{filename}': expected {expected_sha}, got {actual_sha}."
            )
        expected_size = manifest.artifact_sizes_bytes.get(filename)
        if expected_size is not None:
            actual_size = artifact_path.stat().st_size
            if actual_size != expected_size:
                raise IndexIntegrityError(
                    f"Byte size mismatch for '{filename}': expected {expected_size}, got {actual_size}."
                )

    chunks: list[DocumentChunk] = []
    chunk_id_to_pos: dict[str, int] = {}
    try:
        raw_lines = chunks_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise IndexIntegrityError(f"Failed reading {_CHUNKS_FILENAME}: {exc}") from exc

    for line_no, line in enumerate(raw_lines, 1):
        if not line.strip():
            continue
        try:
            chunk = DocumentChunk.model_validate_json(line)
        except (ValidationError, ValueError) as exc:
            raise IndexIntegrityError(
                f"Corrupt DocumentChunk at {_CHUNKS_FILENAME}:{line_no}: {exc}"
            ) from exc
        if chunk.chunk_id in chunk_id_to_pos:
            raise IndexIntegrityError(f"Duplicate chunk_id '{chunk.chunk_id}' in {_CHUNKS_FILENAME}.")
        chunk_id_to_pos[chunk.chunk_id] = len(chunks)
        chunks.append(chunk)

    if len(chunks) != manifest.chunk_count:
        raise IndexIntegrityError(
            f"Chunk count mismatch: manifest declares {manifest.chunk_count}, found {len(chunks)}."
        )

    try:
        mapping_payload = json.loads(mapping_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IndexIntegrityError(f"Corrupt {_MAPPING_FILENAME}: {exc}") from exc

    if not isinstance(mapping_payload, dict) or len(mapping_payload) != len(chunks):
        raise IndexIntegrityError(
            f"{_MAPPING_FILENAME} cardinality mismatch: expected {len(chunks)} entries."
        )

    for pos, chunk in enumerate(chunks):
        mapped_id = mapping_payload.get(str(pos))
        if mapped_id != chunk.chunk_id:
            raise IndexIntegrityError(
                f"{_MAPPING_FILENAME} mismatch at vec_id={pos}: expected '{chunk.chunk_id}', got '{mapped_id}'."
            )

    return manifest, chunks, chunk_id_to_pos, faiss_path


@dataclass(slots=True)
class LoadedRAGIndex:
    """Verified runtime RAG retrieval container holding BM25 + optional FAISS index."""

    manifest: IndexManifest
    chunks: list[DocumentChunk]
    chunk_id_to_pos: dict[str, int]
    bm25: BM25Okapi | None
    bm25_tokenized_corpus: list[list[str]]
    faiss_index: Any | None
    compatibility: IndexCompatibilityReport

    @property
    def vector_ready(self) -> bool:
        return self.faiss_index is not None and self.compatibility.vector_index_ready

    @property
    def bm25_ready(self) -> bool:
        return self.bm25 is not None and self.compatibility.bm25_ready

    def search_bm25(
        self,
        query: str,
        *,
        top_k: int = 25,
        allowed_positions: set[int] | None = None,
    ) -> list[tuple[int, float]]:
        """Score lexical query via BM25, enforcing `allowed_positions` BEFORE taking `top_k`."""
        if top_k <= 0 or self.bm25 is None or not self.chunks:
            return []

        query_tokens = tokenize_financial_text(query)
        if not query_tokens:
            return []

        if allowed_positions is not None:
            candidate_positions = sorted(p for p in allowed_positions if 0 <= p < len(self.chunks))
            if not candidate_positions:
                return []
            raw_scores = self.bm25.get_batch_scores(query_tokens, candidate_positions)
            scored = [
                (pos, float(score))
                for pos, score in zip(candidate_positions, raw_scores, strict=True)
                if float(score) > 0.0
            ]
        else:
            raw_scores_arr = self.bm25.get_scores(query_tokens)
            scored = [
                (pos, float(score))
                for pos, score in enumerate(raw_scores_arr.tolist())
                if float(score) > 0.0
            ]

        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:top_k]

    def search_vector(
        self,
        query_vector: np.ndarray,
        *,
        top_k: int = 25,
        allowed_positions: set[int] | None = None,
    ) -> list[tuple[int, float]]:
        """Exact cosine/IP search via FAISS IndexIDMap2 with pre-filtered IDSelector support."""
        if top_k <= 0 or self.faiss_index is None or not self.chunks:
            return []

        q = np.asarray(query_vector, dtype=np.float32)
        if q.ndim == 1:
            q = q.reshape(1, -1)
        elif not (q.ndim == 2 and q.shape[0] == 1):
            raise ValueError(f"Expected 1D or (1, D) query_vector, got shape {q.shape}.")

        if q.shape[1] != self.faiss_index.d:
            raise ValueError(
                f"Query vector dimension {q.shape[1]} != FAISS index dimension {self.faiss_index.d}."
            )
        if not np.all(np.isfinite(q)):
            raise ValueError("Query vector contains non-finite values (NaN or Inf).")

        q = np.ascontiguousarray(q, dtype=np.float32)
        if self.manifest.normalized_vectors:
            norm = float(np.linalg.norm(q))
            if norm == 0.0:
                raise ValueError("Query vector has zero norm.")
            if not np.isclose(norm, 1.0, atol=1e-3):
                q = np.ascontiguousarray(q / norm, dtype=np.float32)

        if allowed_positions is not None:
            faiss_mod = _get_faiss()
            if faiss_mod is None:
                return []
            candidate_positions = sorted(p for p in allowed_positions if 0 <= p < len(self.chunks))
            if not candidate_positions:
                return []
            allowed_set = set(candidate_positions)
            k = min(top_k, len(candidate_positions))
            selector = faiss_mod.IDSelectorArray(np.asarray(candidate_positions, dtype=np.int64))
            params = faiss_mod.SearchParameters(sel=selector)
            scores, ids = self.faiss_index.search(q, k, params=params)
            results = [
                (int(pos), float(score))
                for pos, score in zip(ids[0].tolist(), scores[0].tolist(), strict=True)
                if int(pos) >= 0 and int(pos) in allowed_set
            ]
        else:
            k = min(top_k, len(self.chunks))
            scores, ids = self.faiss_index.search(q, k)
            results = [
                (int(pos), float(score))
                for pos, score in zip(ids[0].tolist(), scores[0].tolist(), strict=True)
                if 0 <= int(pos) < len(self.chunks)
            ]

        results.sort(key=lambda item: (-item[1], item[0]))
        return results[:top_k]


def _evaluate_compatibility(
    index_dir: Path,
    *,
    db_path: Path | None,
    expected_embedding_model_id: str | None,
    verified_manifest: IndexManifest | None = None,
    verified_faiss_path: Path | None = None,
    integrity_error: str | None = None,
) -> IndexCompatibilityReport:
    warnings: list[str] = []
    errors: list[str] = []

    live_dataset_version: str | None = None
    if db_path is not None:
        if db_path.exists():
            try:
                live_dataset_version = compute_dataset_version(db_path)
            except Exception as exc:
                errors.append(f"Failed computing live DuckDB dataset_version: {exc}")
        else:
            errors.append(f"DuckDB database does not exist at {db_path}.")

    manifest_candidate = index_dir / _MANIFEST_FILENAME
    index_exists = index_dir.exists() and manifest_candidate.exists()
    if not index_exists:
        errors.append(f"RAG index not found at {index_dir}.")
        return IndexCompatibilityReport(
            compatible=False,
            index_exists=False,
            dataset_version_match=False,
            checksum_verified=False,
            vector_index_ready=False,
            bm25_ready=False,
            live_dataset_version=live_dataset_version,
            warnings=warnings,
            errors=errors,
        )

    if integrity_error is not None or verified_manifest is None:
        errors.append(integrity_error or "Index integrity verification failed.")
        return IndexCompatibilityReport(
            compatible=False,
            index_exists=True,
            dataset_version_match=False,
            checksum_verified=False,
            vector_index_ready=False,
            bm25_ready=False,
            live_dataset_version=live_dataset_version,
            warnings=warnings,
            errors=errors,
        )

    dataset_version_match = True
    if db_path is not None:
        if live_dataset_version is None:
            dataset_version_match = False
        elif verified_manifest.dataset_version != live_dataset_version:
            dataset_version_match = False
            errors.append(
                "Dataset version mismatch: "
                f"index={verified_manifest.dataset_version}, live={live_dataset_version}."
            )

    bm25_ready = True
    vector_index_ready = False
    if not verified_manifest.vector_index_available or verified_faiss_path is None:
        warnings.append("Index built without dense vector index; BM25 lexical retrieval only.")
        if expected_embedding_model_id and expected_embedding_model_id != "disabled":
            errors.append(
                f"Vector index unavailable in {index_dir}, but runtime expects embedding model '{expected_embedding_model_id}'."
            )
    elif not _has_faiss():
        warnings.append("faiss-cpu is not installed; falling back to BM25 lexical retrieval.")
    elif expected_embedding_model_id == "disabled":
        warnings.append("Embedding provider is disabled at runtime; falling back to BM25 lexical retrieval.")
    elif (
        expected_embedding_model_id is not None
        and expected_embedding_model_id != verified_manifest.embedding_model_id
    ):
        errors.append(
            "Embedding model mismatch: "
            f"index='{verified_manifest.embedding_model_id}', expected='{expected_embedding_model_id}'."
        )
    else:
        vector_index_ready = True

    compatible = not errors and dataset_version_match and bm25_ready
    return IndexCompatibilityReport(
        compatible=compatible,
        index_exists=True,
        dataset_version_match=dataset_version_match,
        checksum_verified=True,
        vector_index_ready=vector_index_ready,
        bm25_ready=bm25_ready,
        index_version=verified_manifest.index_version,
        index_dataset_version=verified_manifest.dataset_version,
        live_dataset_version=live_dataset_version,
        embedding_model_id=verified_manifest.embedding_model_id,
        warnings=warnings,
        errors=errors,
    )


def check_compatibility(
    index_dir: str | Path,
    *,
    db_path: str | Path | None = None,
    expected_embedding_model_id: str | None = None,
) -> IndexCompatibilityReport:
    """Inspect index existence, checksum integrity, schema, DuckDB version, and embedding model."""
    root = Path(index_dir)
    resolved_db = Path(db_path) if db_path is not None else None
    try:
        manifest, _, _, faiss_path = _verify_and_read_artifacts(root)
        return _evaluate_compatibility(
            root,
            db_path=resolved_db,
            expected_embedding_model_id=expected_embedding_model_id,
            verified_manifest=manifest,
            verified_faiss_path=faiss_path,
        )
    except IndexIntegrityError as exc:
        return _evaluate_compatibility(
            root,
            db_path=resolved_db,
            expected_embedding_model_id=expected_embedding_model_id,
            integrity_error=str(exc),
        )


def build_and_save_index(
    index_dir: str | Path,
    chunks: Sequence[DocumentChunk],
    *,
    vectors: np.ndarray | None = None,
    provider: EmbeddingProvider | None = None,
    embedding_config: EmbeddingConfig | None = None,
    chunking_config: ChunkerConfig | dict[str, Any] | None = None,
    inaccessible_sources: Sequence[str] | None = None,
    db_path: str | Path | None = None,
    dataset_version: str | None = None,
    index_version: str | None = None,
) -> LoadedRAGIndex:
    """Deterministically sort chunks, build FAISS + BM25, persist artifacts, and return LoadedRAGIndex."""
    t0 = time.perf_counter()
    root = Path(index_dir)
    root.mkdir(parents=True, exist_ok=True)

    # Sort deterministically while preserving permutation to keep `vectors` aligned.
    indexed_chunks = sorted(
        enumerate(chunks),
        key=lambda item: (item[1].source_id, item[1].chunk_index_in_source, item[1].chunk_id),
    )
    sorted_chunks = [item[1] for item in indexed_chunks]
    seen_ids: set[str] = set()
    for chunk in sorted_chunks:
        if chunk.chunk_id in seen_ids:
            raise ValueError(f"Duplicate chunk_id '{chunk.chunk_id}' cannot be indexed.")
        seen_ids.add(chunk.chunk_id)

    sorted_vectors: np.ndarray | None = None
    if vectors is not None:
        raw_vecs = np.asarray(vectors, dtype=np.float32)
        if raw_vecs.ndim != 2 or raw_vecs.shape[0] != len(chunks):
            raise ValueError(
                f"Vectors shape {raw_vecs.shape} does not match chunk count {len(chunks)}."
            )
        if len(sorted_chunks) > 0:
            perm = [item[0] for item in indexed_chunks]
            sorted_vectors = np.ascontiguousarray(raw_vecs[perm], dtype=np.float32)
            if sorted_vectors.shape[1] <= 0:
                raise ValueError(f"Invalid vector dimension {sorted_vectors.shape[1]}.")
            if not np.all(np.isfinite(sorted_vectors)):
                raise ValueError("Index vectors contain NaN or Inf values.")

    if provider is not None:
        embedding_backend = getattr(provider, "backend", "custom")
        embedding_model_id = provider.model_id
        embedding_model_version = provider.model_version
        normalized_vectors = bool(getattr(provider, "normalize_embeddings", True))
        embedding_dimension = (
            int(sorted_vectors.shape[1])
            if sorted_vectors is not None
            else int(provider.dimension)
        )
    elif embedding_config is not None:
        embedding_backend = embedding_config.backend
        embedding_model_id = embedding_config.model_id
        embedding_model_version = embedding_config.model_version
        normalized_vectors = bool(embedding_config.normalize_embeddings)
        embedding_dimension = (
            int(sorted_vectors.shape[1])
            if sorted_vectors is not None
            else int(embedding_config.expected_dimension or 0)
        )
    elif sorted_vectors is not None:
        embedding_backend = "custom"
        embedding_model_id = "custom"
        embedding_model_version = "1.0"
        normalized_vectors = True
        embedding_dimension = int(sorted_vectors.shape[1])
    else:
        embedding_backend = "disabled"
        embedding_model_id = "disabled"
        embedding_model_version = "0"
        normalized_vectors = False
        embedding_dimension = 0

    vector_index_available = sorted_vectors is not None and len(sorted_chunks) > 0
    faiss_mod = _get_faiss() if vector_index_available else None
    if vector_index_available and faiss_mod is None:
        raise RuntimeError("faiss-cpu is required to build a dense vector index.")
    if vector_index_available and not normalized_vectors:
        raise ValueError("FAISS IndexFlatIP cosine index requires L2-normalized vectors.")
    if vector_index_available and sorted_vectors is not None:
        norms = np.linalg.norm(sorted_vectors, axis=1)
        if not np.allclose(norms, 1.0, atol=1e-3):
            raise ValueError(
                f"Expected L2-normalized vectors (~1.0) for FAISS IndexFlatIP, got [{norms.min():.4f}, {norms.max():.4f}]."
            )

    resolved_db = Path(db_path) if db_path is not None else None
    if dataset_version is not None:
        resolved_dataset_version = str(dataset_version)
    elif resolved_db is not None and resolved_db.exists():
        resolved_dataset_version = compute_dataset_version(resolved_db)
    else:
        resolved_dataset_version = "unknown"

    corpus_hash = _compute_corpus_hash(sorted_chunks)
    resolved_index_version = (
        str(index_version)
        if index_version
        else f"{RAG_SCHEMA_VERSION}-{resolved_dataset_version[:8]}-{corpus_hash[:8]}"
    )

    # Stage all index artifacts before promoting into root so readers never observe a torn half-updated index.
    stage_dir = root / f".stage.{os.getpid()}"
    backup_dir = root / ".previous_version"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    chunks_path = _resolve_safe_artifact_path(root, _CHUNKS_FILENAME)
    mapping_path = _resolve_safe_artifact_path(root, _MAPPING_FILENAME)
    faiss_path = _resolve_safe_artifact_path(root, _FAISS_FILENAME)
    manifest_path = _resolve_safe_artifact_path(root, _MANIFEST_FILENAME)

    stage_chunks = stage_dir / _CHUNKS_FILENAME
    stage_mapping = stage_dir / _MAPPING_FILENAME
    stage_faiss = stage_dir / _FAISS_FILENAME
    stage_manifest = stage_dir / _MANIFEST_FILENAME

    faiss_index: Any | None = None
    try:
        jsonl_payload = (
            "\n".join(chunk.model_dump_json() for chunk in sorted_chunks) + ("\n" if sorted_chunks else "")
        ).encode("utf-8")
        _atomic_write_bytes(stage_chunks, jsonl_payload)

        chunk_mapping = {str(idx): chunk.chunk_id for idx, chunk in enumerate(sorted_chunks)}
        chunk_id_to_pos = {chunk.chunk_id: idx for idx, chunk in enumerate(sorted_chunks)}
        tokenized_corpus = [tokenize_financial_text(chunk.retrieval_text) for chunk in sorted_chunks]
        bm25 = _build_bm25(tokenized_corpus)
        _atomic_write_bytes(
            stage_mapping,
            json.dumps(chunk_mapping, indent=2).encode("utf-8"),
        )

        if vector_index_available and sorted_vectors is not None and faiss_mod is not None:
            base_index = faiss_mod.IndexFlatIP(embedding_dimension)
            faiss_index = faiss_mod.IndexIDMap2(base_index)
            ids = np.arange(len(sorted_chunks), dtype=np.int64)
            faiss_index.add_with_ids(sorted_vectors, ids)
            faiss_mod.write_index(faiss_index, str(stage_faiss))

        artifact_paths: list[tuple[str, Path]] = [
            (_CHUNKS_FILENAME, stage_chunks),
            (_MAPPING_FILENAME, stage_mapping),
        ]
        if vector_index_available:
            artifact_paths.append((_FAISS_FILENAME, stage_faiss))

        checksums = {name: _sha256_file(path) for name, path in artifact_paths}
        sizes = {name: path.stat().st_size for name, path in artifact_paths}

        if isinstance(chunking_config, ChunkerConfig):
            chunking_dict = chunking_config.model_dump()
        elif isinstance(chunking_config, dict):
            chunking_dict = dict(chunking_config)
        else:
            chunking_dict = {}

        manifest = IndexManifest(
            schema_version=RAG_SCHEMA_VERSION,
            index_version=resolved_index_version,
            dataset_version=resolved_dataset_version,
            corpus_hash=corpus_hash,
            embedding_backend=embedding_backend,
            embedding_model_id=embedding_model_id,
            embedding_model_version=embedding_model_version,
            embedding_dimension=embedding_dimension,
            normalized_vectors=normalized_vectors,
            faiss_metric="ip_cosine" if vector_index_available else "none",
            vector_index_available=vector_index_available,
            chunking_config=chunking_dict,
            chunk_count=len(sorted_chunks),
            source_count=len({chunk.source_id for chunk in sorted_chunks}),
            inaccessible_sources=sorted(set(inaccessible_sources or [])),
            built_at=datetime.now(timezone.utc).isoformat(),
            build_duration_seconds=round(time.perf_counter() - t0, 6),
            artifact_checksums=checksums,
            artifact_sizes_bytes=sizes,
        )
        _atomic_write_bytes(stage_manifest, manifest.model_dump_json(indent=2).encode("utf-8"))

        # Promote under lock with rollback snapshot preserved in `.previous_version`.
        all_names = (_CHUNKS_FILENAME, _MAPPING_FILENAME, _FAISS_FILENAME, _MANIFEST_FILENAME)
        with get_path_lock(manifest_path), advisory_file_lock(manifest_path, exclusive=True):
            had_existing = any((root / n).exists() for n in all_names)
            if had_existing:
                if backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
                backup_dir.mkdir(parents=True, exist_ok=True)
                for n in all_names:
                    cur_f = root / n
                    if cur_f.exists():
                        shutil.copy2(cur_f, backup_dir / n)
            try:
                os.replace(stage_chunks, chunks_path)
                os.replace(stage_mapping, mapping_path)
                if vector_index_available and stage_faiss.exists():
                    os.replace(stage_faiss, faiss_path)
                elif faiss_path.exists():
                    faiss_path.unlink()
                os.replace(stage_manifest, manifest_path)
                compatibility = _evaluate_compatibility(
                    root,
                    db_path=resolved_db,
                    expected_embedding_model_id=embedding_model_id if vector_index_available else None,
                    verified_manifest=manifest,
                    verified_faiss_path=faiss_path if vector_index_available else None,
                )
            except Exception:
                if had_existing and backup_dir.exists():
                    for n in all_names:
                        bak_f = backup_dir / n
                        if bak_f.exists():
                            shutil.copy2(bak_f, root / n)
                raise
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
    return LoadedRAGIndex(
        manifest=manifest,
        chunks=sorted_chunks,
        chunk_id_to_pos=chunk_id_to_pos,
        bm25=bm25,
        bm25_tokenized_corpus=tokenized_corpus,
        faiss_index=faiss_index,
        compatibility=compatibility,
    )


def load_index(
    index_dir: str | Path,
    *,
    db_path: str | Path | None = None,
    expected_embedding_model_id: str | None = None,
    strict_compatibility: bool = False,
    load_vectors: bool = True,
) -> LoadedRAGIndex:
    """Verify integrity & checksums, then load FAISS + BM25 index into `LoadedRAGIndex`."""
    root = Path(index_dir)
    resolved_db = Path(db_path) if db_path is not None else None
    manifest, chunks, chunk_id_to_pos, faiss_path = _verify_and_read_artifacts(root)

    compatibility = _evaluate_compatibility(
        root,
        db_path=resolved_db,
        expected_embedding_model_id=expected_embedding_model_id,
        verified_manifest=manifest,
        verified_faiss_path=faiss_path,
    )
    if not compatibility.dataset_version_match or (strict_compatibility and not compatibility.compatible):
        raise IndexCompatibilityError("; ".join(compatibility.errors) or "Incompatible RAG index.")

    faiss_index: Any | None = None
    should_load_vectors = bool(
        load_vectors
        and expected_embedding_model_id != "disabled"
        and manifest.vector_index_available
        and faiss_path is not None
    )
    faiss_mod = _get_faiss() if should_load_vectors else None
    if should_load_vectors and faiss_mod is not None:
        try:
            faiss_index = faiss_mod.read_index(str(faiss_path))
        except Exception as exc:
            raise IndexIntegrityError(f"Failed loading FAISS index {faiss_path}: {exc}") from exc
        if faiss_index.ntotal != len(chunks):
            raise IndexIntegrityError(
                f"FAISS vector count mismatch: ntotal={faiss_index.ntotal} != chunk_count={len(chunks)}."
            )
        if faiss_index.d != manifest.embedding_dimension:
            raise IndexIntegrityError(
                f"FAISS dimension mismatch: d={faiss_index.d} != manifest={manifest.embedding_dimension}."
            )

    tokenized_corpus = [tokenize_financial_text(chunk.retrieval_text) for chunk in chunks]
    bm25 = _build_bm25(tokenized_corpus)

    return LoadedRAGIndex(
        manifest=manifest,
        chunks=chunks,
        chunk_id_to_pos=chunk_id_to_pos,
        bm25=bm25,
        bm25_tokenized_corpus=tokenized_corpus,
        faiss_index=faiss_index,
        compatibility=compatibility,
    )


class RAGIndexStore:
    """Convenience OOP store binding an `index_dir` to versioned index operations."""

    def __init__(self, index_dir: str | Path) -> None:
        self.index_dir = Path(index_dir)

    def build_and_save_index(
        self,
        chunks: Sequence[DocumentChunk],
        *,
        vectors: np.ndarray | None = None,
        provider: EmbeddingProvider | None = None,
        embedding_config: EmbeddingConfig | None = None,
        chunking_config: ChunkerConfig | dict[str, Any] | None = None,
        inaccessible_sources: Sequence[str] | None = None,
        db_path: str | Path | None = None,
        dataset_version: str | None = None,
        index_version: str | None = None,
    ) -> LoadedRAGIndex:
        return build_and_save_index(
            self.index_dir,
            chunks,
            vectors=vectors,
            provider=provider,
            embedding_config=embedding_config,
            chunking_config=chunking_config,
            inaccessible_sources=inaccessible_sources,
            db_path=db_path,
            dataset_version=dataset_version,
            index_version=index_version,
        )

    def load_index(
        self,
        *,
        db_path: str | Path | None = None,
        expected_embedding_model_id: str | None = None,
        strict_compatibility: bool = False,
    ) -> LoadedRAGIndex:
        return load_index(
            self.index_dir,
            db_path=db_path,
            expected_embedding_model_id=expected_embedding_model_id,
            strict_compatibility=strict_compatibility,
        )

    def check_compatibility(
        self,
        *,
        db_path: str | Path | None = None,
        expected_embedding_model_id: str | None = None,
    ) -> IndexCompatibilityReport:
        return check_compatibility(
            self.index_dir,
            db_path=db_path,
            expected_embedding_model_id=expected_embedding_model_id,
        )


__all__ = [
    "IndexCompatibilityError",
    "IndexIntegrityError",
    "LoadedRAGIndex",
    "RAGIndexStore",
    "build_and_save_index",
    "check_compatibility",
    "compute_dataset_version",
    "load_index",
    "tokenize_financial_text",
]
