"""Embedding provider abstractions, deterministic hashing fallback, and persistent cache (R4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Literal, Protocol, runtime_checkable

import numpy as np

from quantour.rag.schemas import DocumentChunk, EmbeddingConfig

logger = logging.getLogger(__name__)

_DEFAULT_BGE_MODEL_ID = "BAAI/bge-small-en-v1.5"
_BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
_KNOWN_MODEL_DIMENSIONS: dict[str, int] = {
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "BAAI/bge-large-en-v1.5": 1024,
    "intfloat/e5-small-v2": 384,
    "intfloat/e5-base-v2": 768,
    "intfloat/e5-large-v2": 1024,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "all-MiniLM-L6-v2": 384,
    "quantour-hash-384-v1": 384,
}
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Model-agnostic embedding interface decoupling encoders from retrieval storage."""

    backend: str
    model_id: str
    model_version: str
    normalize_embeddings: bool

    @property
    def dimension(self) -> int: ...

    @property
    def device_used(self) -> str: ...

    def is_available(self) -> bool: ...

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, query: str) -> np.ndarray: ...


def resolve_embedding_device(device: Literal["auto", "cpu", "cuda"] | str) -> str:
    """Resolve 'auto' to 'cuda' if available else 'cpu', or validate explicit device."""
    normalized = str(device or "auto").strip().lower()
    if normalized in {"cpu", "cuda"}:
        return normalized
    if normalized != "auto":
        raise ValueError(f"Unsupported embedding device '{device}'. Allowed: auto, cpu, cuda.")
    if importlib.util.find_spec("torch") is None:
        return "cpu"
    try:
        import torch  # noqa: PLC0415

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def get_model_prefixes(
    model_id: str,
    *,
    use_bge_query_instruction: bool = True,
) -> tuple[str, str]:
    """Return `(query_prefix, passage_prefix)` appropriate for the embedding family."""
    lower = model_id.strip().lower()
    if "e5" in lower:
        return ("query: ", "passage: ")
    if "bge" in lower and "reranker" not in lower:
        if use_bge_query_instruction:
            return (_BGE_QUERY_INSTRUCTION, "")
        return ("", "")
    return ("", "")


def format_text_for_model(
    text: str,
    *,
    model_id: str,
    role: Literal["query", "passage"],
    use_bge_query_instruction: bool = True,
) -> str:
    """Apply model-specific query/passage prefix without double-prefixing."""
    query_prefix, passage_prefix = get_model_prefixes(
        model_id,
        use_bge_query_instruction=use_bge_query_instruction,
    )
    prefix = query_prefix if role == "query" else passage_prefix
    if not prefix or text.startswith(prefix):
        return text
    return f"{prefix}{text}"


def _validate_embedding_matrix(
    vectors: Any,
    *,
    expected_dim: int | None,
    normalize_embeddings: bool,
    expected_rows: int | None = None,
) -> np.ndarray:
    """Validate 2D float32 embedding matrix shape, finiteness, and unit L2 norms."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D embedding matrix, got shape {arr.shape} (ndim={arr.ndim}).")
    if expected_rows is not None and arr.shape[0] != expected_rows:
        raise ValueError(f"Expected {expected_rows} embedding rows, got {arr.shape[0]}.")
    if expected_dim is not None and expected_dim > 0 and arr.shape[1] != expected_dim:
        raise ValueError(f"Embedding dimension mismatch: expected {expected_dim}, got {arr.shape[1]}.")
    if arr.shape[1] <= 0:
        raise ValueError(f"Embedding dimension must be positive, got {arr.shape[1]}.")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Embedding matrix contains non-finite values (NaN or Inf).")
    if normalize_embeddings and arr.shape[0] > 0:
        norms = np.linalg.norm(arr, axis=1)
        if not np.allclose(norms, 1.0, atol=1e-3):
            raise ValueError(
                f"Expected L2-normalized vectors (~1.0), got norm range [{norms.min():.4f}, {norms.max():.4f}]."
            )
    return np.ascontiguousarray(arr, dtype=np.float32)


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".{target_path.name}.{os.getpid()}.tmp"
    try:
        tmp_path.write_bytes(payload)
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


class SentenceTransformerEmbeddingProvider:
    """Lazy-loaded HuggingFace SentenceTransformer embedding provider."""

    backend: str = "sentence_transformers"

    def __init__(
        self,
        model_id: str = _DEFAULT_BGE_MODEL_ID,
        *,
        model_version: str = "1.5",
        device: Literal["auto", "cpu", "cuda"] | str = "auto",
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        expected_dimension: int | None = None,
        use_bge_query_instruction: bool = True,
    ) -> None:
        self.model_id = str(model_id).strip() or _DEFAULT_BGE_MODEL_ID
        self.model_version = str(model_version).strip() or "1.0"
        self._requested_device = str(device or "auto").strip().lower()
        if self._requested_device not in {"auto", "cpu", "cuda"}:
            raise ValueError(f"Unsupported device '{device}'. Allowed: auto, cpu, cuda.")
        self.batch_size = max(1, int(batch_size))
        self.normalize_embeddings = bool(normalize_embeddings)
        self._expected_dimension = int(expected_dimension) if expected_dimension is not None else None
        self.use_bge_query_instruction = bool(use_bge_query_instruction)

        self._model: Any = None
        self._resolved_dimension: int | None = None
        self._device_used: str | None = (
            self._requested_device if self._requested_device in {"cpu", "cuda"} else None
        )
        self._load_error: str | None = None

    @property
    def dimension(self) -> int:
        if self._resolved_dimension is not None:
            return self._resolved_dimension
        if self._expected_dimension is not None:
            return self._expected_dimension
        return _KNOWN_MODEL_DIMENSIONS.get(self.model_id, 0)

    @property
    def device_used(self) -> str:
        if self._device_used is None:
            self._device_used = resolve_embedding_device(self._requested_device)
        return self._device_used

    def is_available(self) -> bool:
        """Check dependency presence without loading PyTorch model weights."""
        if self._load_error is not None:
            return False
        return (
            importlib.util.find_spec("sentence_transformers") is not None
            and importlib.util.find_spec("torch") is not None
        )

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model
        if not self.is_available():
            raise RuntimeError(
                self._load_error or "sentence_transformers or torch dependency is unavailable."
            )
        try:
            from sentence_transformers import SentenceTransformer  # noqa: PLC0415

            target_device = self.device_used
            model = SentenceTransformer(self.model_id, device=target_device)
            dim_getter = getattr(model, "get_embedding_dimension", None) or getattr(
                model, "get_sentence_embedding_dimension", None
            )
            if callable(dim_getter):
                raw_dim = dim_getter()
                if isinstance(raw_dim, int) and raw_dim > 0:
                    if self._expected_dimension is not None and raw_dim != self._expected_dimension:
                        raise ValueError(
                            f"Model '{self.model_id}' dimension {raw_dim} != expected {self._expected_dimension}."
                        )
                    self._resolved_dimension = raw_dim
            self._model = model
            return self._model
        except Exception as exc:
            self._load_error = f"{type(exc).__name__}: {exc}"
            raise

    def _encode_batch(self, texts: Sequence[str], *, role: Literal["query", "passage"]) -> np.ndarray:
        if not texts:
            dim = self.dimension
            if dim <= 0:
                model = self._ensure_loaded()
                dim = self._resolved_dimension or int(model.get_sentence_embedding_dimension() or 0)
            return np.empty((0, max(0, dim)), dtype=np.float32)

        model = self._ensure_loaded()
        formatted = [
            format_text_for_model(
                str(text),
                model_id=self.model_id,
                role=role,
                use_bge_query_instruction=self.use_bge_query_instruction,
            )
            for text in texts
        ]
        raw = model.encode(
            formatted,
            batch_size=self.batch_size,
            normalize_embeddings=self.normalize_embeddings,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        expected_dim = self._expected_dimension or self._resolved_dimension
        validated = _validate_embedding_matrix(
            raw,
            expected_dim=expected_dim,
            normalize_embeddings=self.normalize_embeddings,
            expected_rows=len(formatted),
        )
        if self._resolved_dimension is None:
            self._resolved_dimension = int(validated.shape[1])
        return validated

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode_batch(texts, role="passage")

    def embed_query(self, query: str) -> np.ndarray:
        matrix = self._encode_batch([query], role="query")
        return np.ascontiguousarray(matrix[0], dtype=np.float32)


class DeterministicHashingEmbeddingProvider:
    """Zero-network deterministic signed-hash n-gram embedding provider for tests & offline checks."""

    backend: str = "hashing"

    def __init__(
        self,
        model_id: str = "quantour-hash-384-v1",
        *,
        model_version: str = "1.0",
        dimension: int = 384,
        normalize_embeddings: bool = True,
    ) -> None:
        if dimension <= 0:
            raise ValueError(f"Hashing dimension must be positive, got {dimension}.")
        self.model_id = str(model_id).strip() or "quantour-hash-384-v1"
        self.model_version = str(model_version).strip() or "1.0"
        self._dimension = int(dimension)
        self.normalize_embeddings = bool(normalize_embeddings)
        self._device_used = "cpu"

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def device_used(self) -> str:
        return self._device_used

    def is_available(self) -> bool:
        return True

    def _hash_feature(self, feature: str, weight: float, target: np.ndarray) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % self._dimension
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        target[bucket] += sign * weight

    def _encode_single(self, text: str) -> np.ndarray:
        vec = np.zeros(self._dimension, dtype=np.float64)
        normalized = re.sub(r"\s+", " ", text.lower().strip())
        words = _TOKEN_RE.findall(normalized)

        for tok in words:
            self._hash_feature(f"w1:{tok}", 2.0, vec)
            padded = f"<{tok}>"
            for n in (3, 4):
                if len(padded) >= n:
                    for idx in range(len(padded) - n + 1):
                        self._hash_feature(f"c{n}:{padded[idx : idx + n]}", 0.5, vec)

        for idx in range(len(words) - 1):
            self._hash_feature(f"w2:{words[idx]}_{words[idx + 1]}", 1.5, vec)

        norm = float(np.linalg.norm(vec))
        if norm == 0.0:
            vec[0] = 1.0
            norm = 1.0
        if self.normalize_embeddings:
            vec /= norm
        return vec.astype(np.float32)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self._dimension), dtype=np.float32)
        matrix = np.vstack([self._encode_single(str(text)) for text in texts])
        return _validate_embedding_matrix(
            matrix,
            expected_dim=self._dimension,
            normalize_embeddings=self.normalize_embeddings,
            expected_rows=len(texts),
        )

    def embed_query(self, query: str) -> np.ndarray:
        matrix = self.embed_documents([query])
        return np.ascontiguousarray(matrix[0], dtype=np.float32)


class DisabledEmbeddingProvider:
    """Explicit no-op provider used when embeddings are disabled or dependencies cannot run."""

    backend: str = "disabled"
    normalize_embeddings: bool = False

    def __init__(self, model_id: str = "disabled", model_version: str = "0") -> None:
        self.model_id = str(model_id).strip() or "disabled"
        self.model_version = str(model_version).strip() or "0"

    @property
    def dimension(self) -> int:
        return 0

    @property
    def device_used(self) -> str:
        return "none"

    def is_available(self) -> bool:
        return False

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        raise RuntimeError("Embedding provider is disabled (backend='disabled').")

    def embed_query(self, query: str) -> np.ndarray:
        raise RuntimeError("Embedding provider is disabled (backend='disabled').")


def build_embedding_provider(config: EmbeddingConfig) -> EmbeddingProvider:
    """Construct the configured `EmbeddingProvider` implementation."""
    if config.backend == "sentence_transformers":
        return SentenceTransformerEmbeddingProvider(
            model_id=config.model_id,
            model_version=config.model_version,
            device=config.device,
            batch_size=config.batch_size,
            normalize_embeddings=config.normalize_embeddings,
            expected_dimension=config.expected_dimension,
        )
    if config.backend == "hashing":
        model_id = (
            "quantour-hash-384-v1"
            if config.model_id == _DEFAULT_BGE_MODEL_ID
            else config.model_id
        )
        return DeterministicHashingEmbeddingProvider(
            model_id=model_id,
            model_version=config.model_version,
            dimension=config.expected_dimension or 384,
            normalize_embeddings=config.normalize_embeddings,
        )
    if config.backend == "disabled":
        model_id = "disabled" if config.model_id == _DEFAULT_BGE_MODEL_ID else config.model_id
        return DisabledEmbeddingProvider(model_id=model_id, model_version=config.model_version)
    raise ValueError(f"Unsupported embedding backend '{config.backend}'.")


class EmbeddingCache:
    """Pickle-free persistent content-hash vector cache (`embeddings.npz` + `meta.json`)."""

    def __init__(self, cache_dir: str | Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.npz_path = self.cache_dir / "embeddings.npz"
        self.meta_path = self.cache_dir / "meta.json"

    def load_metadata(self) -> dict[str, Any] | None:
        if not self.meta_path.exists():
            return None
        try:
            payload = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
        except Exception as exc:
            logger.warning("Ignoring unreadable embedding cache metadata %s: %s", self.meta_path, exc)
            return None

    def load_matching(
        self,
        *,
        model_id: str,
        model_version: str,
        dimension: int | None,
        normalize_embeddings: bool,
    ) -> dict[str, np.ndarray]:
        """Load cached vectors only if cache metadata matches the active model contract."""
        if not self.meta_path.exists() or not self.npz_path.exists():
            return {}
        meta = self.load_metadata()
        if meta is None:
            return {}
        if (
            meta.get("model_id") != model_id
            or meta.get("model_version") != model_version
            or bool(meta.get("normalize_embeddings")) != bool(normalize_embeddings)
        ):
            return {}

        meta_dim = meta.get("dimension")
        if not isinstance(meta_dim, int) or meta_dim <= 0:
            return {}
        if dimension is not None and dimension > 0 and meta_dim != dimension:
            return {}

        try:
            with np.load(self.npz_path, allow_pickle=False) as archive:
                if "content_hashes" not in archive or "vectors" not in archive:
                    return {}
                hashes = archive["content_hashes"]
                vectors = archive["vectors"]
                if hashes.ndim != 1 or len(hashes) != vectors.shape[0]:
                    return {}
                if len(hashes) == 0:
                    return {}
                validated = _validate_embedding_matrix(
                    vectors,
                    expected_dim=meta_dim,
                    normalize_embeddings=normalize_embeddings,
                    expected_rows=len(hashes),
                )
                return {
                    str(content_hash): np.ascontiguousarray(validated[idx], dtype=np.float32)
                    for idx, content_hash in enumerate(hashes.tolist())
                }
        except Exception as exc:
            logger.warning("Ignoring invalid embedding cache archive %s: %s", self.npz_path, exc)
            return {}

    def save(
        self,
        *,
        model_id: str,
        model_version: str,
        dimension: int,
        normalize_embeddings: bool,
        vectors_by_hash: Mapping[str, np.ndarray],
    ) -> None:
        """Persist vectors atomically as `.npz` + `meta.json` with zero pickle usage."""
        if dimension <= 0:
            raise ValueError(f"Cannot persist embedding cache with non-positive dimension {dimension}.")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        sorted_hashes = sorted(vectors_by_hash.keys())

        if sorted_hashes:
            max_len = max(len(h) for h in sorted_hashes)
            hash_array = np.asarray(sorted_hashes, dtype=f"<U{max(1, max_len)}")
            stacked = np.vstack([vectors_by_hash[h] for h in sorted_hashes])
            matrix = _validate_embedding_matrix(
                stacked,
                expected_dim=dimension,
                normalize_embeddings=normalize_embeddings,
                expected_rows=len(sorted_hashes),
            )
        else:
            hash_array = np.asarray([], dtype="<U1")
            matrix = np.empty((0, dimension), dtype=np.float32)

        tmp_npz = self.cache_dir / f".embeddings.{os.getpid()}.tmp.npz"
        try:
            np.savez(tmp_npz, content_hashes=hash_array, vectors=matrix)
            os.replace(tmp_npz, self.npz_path)
        finally:
            if tmp_npz.exists():
                tmp_npz.unlink(missing_ok=True)

        meta = {
            "model_id": model_id,
            "model_version": model_version,
            "dimension": int(dimension),
            "normalize_embeddings": bool(normalize_embeddings),
            "count": len(sorted_hashes),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_bytes(
            self.meta_path,
            json.dumps(meta, indent=2, sort_keys=True).encode("utf-8"),
        )


def embed_chunks_incremental(
    chunks: Sequence[DocumentChunk],
    provider: EmbeddingProvider,
    cache_dir: str | Path,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Embed chunks incrementally by `content_hash`, preserving input order."""
    t0 = time.perf_counter()
    if not provider.is_available():
        raise RuntimeError(
            f"Embedding provider '{provider.model_id}' ({provider.backend}) is unavailable."
        )

    total_chunks = len(chunks)
    if total_chunks == 0:
        dim = provider.dimension
        return np.empty((0, max(0, dim)), dtype=np.float32), {
            "cache_hits": 0,
            "newly_embedded": 0,
            "total_chunks": 0,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "device": provider.device_used,
            "dimension": dim,
        }

    cache = EmbeddingCache(cache_dir)
    known_dim = provider.dimension if provider.dimension > 0 else None
    cached_vectors = cache.load_matching(
        model_id=provider.model_id,
        model_version=provider.model_version,
        dimension=known_dim,
        normalize_embeddings=provider.normalize_embeddings,
    )

    missing_texts_by_hash: dict[str, str] = {}
    cache_hits = 0
    for chunk in chunks:
        if chunk.content_hash in cached_vectors:
            cache_hits += 1
        elif chunk.content_hash not in missing_texts_by_hash:
            missing_texts_by_hash[chunk.content_hash] = chunk.retrieval_text

    newly_embedded = total_chunks - cache_hits
    merged_vectors = dict(cached_vectors)

    if missing_texts_by_hash:
        missing_hashes = list(missing_texts_by_hash.keys())
        missing_texts = [missing_texts_by_hash[h] for h in missing_hashes]
        encoded = provider.embed_documents(missing_texts)
        dim = int(encoded.shape[1])
        for idx, content_hash in enumerate(missing_hashes):
            merged_vectors[content_hash] = np.ascontiguousarray(encoded[idx], dtype=np.float32)
        cache.save(
            model_id=provider.model_id,
            model_version=provider.model_version,
            dimension=dim,
            normalize_embeddings=provider.normalize_embeddings,
            vectors_by_hash=merged_vectors,
        )
    else:
        sample = next(iter(merged_vectors.values()))
        dim = int(sample.shape[0])

    ordered_matrix = np.vstack([merged_vectors[chunk.content_hash] for chunk in chunks])
    validated = _validate_embedding_matrix(
        ordered_matrix,
        expected_dim=dim,
        normalize_embeddings=provider.normalize_embeddings,
        expected_rows=total_chunks,
    )
    device_label = (
        provider.device_used
        if newly_embedded > 0 or getattr(provider, "_device_used", None) is not None
        else getattr(provider, "_requested_device", provider.device_used)
    )
    stats = {
        "cache_hits": cache_hits,
        "newly_embedded": newly_embedded,
        "total_chunks": total_chunks,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        "device": device_label,
        "dimension": int(validated.shape[1]),
    }
    return validated, stats


def evaluate_embedding_models(
    chunks: Sequence[DocumentChunk],
    *,
    model_ids: Sequence[str],
    device: str = "auto",
    cache_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Empirically benchmark candidate embedding models over the same chunk corpus."""
    results: list[dict[str, Any]] = []
    for raw_model_id in model_ids:
        model_id = str(raw_model_id).strip()
        if not model_id:
            continue
        t0 = time.perf_counter()
        try:
            if model_id == "quantour-hash-384-v1":
                provider: EmbeddingProvider = DeterministicHashingEmbeddingProvider(model_id=model_id)
            else:
                provider = build_embedding_provider(
                    EmbeddingConfig(
                        backend="sentence_transformers",
                        model_id=model_id,
                        device=device,  # type: ignore[arg-type]
                    )
                )

            if cache_dir is not None:
                slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", model_id).strip("_")
                vectors, stats = embed_chunks_incremental(chunks, provider, Path(cache_dir) / slug)
            else:
                vectors = provider.embed_documents([c.retrieval_text for c in chunks])
                stats = {
                    "cache_hits": 0,
                    "newly_embedded": len(chunks),
                    "total_chunks": len(chunks),
                    "device": provider.device_used,
                    "dimension": int(vectors.shape[1]) if vectors.ndim == 2 else provider.dimension,
                }

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            elapsed_s = max(elapsed_ms / 1000.0, 1e-6)
            norms = np.linalg.norm(vectors, axis=1) if len(vectors) > 0 else np.asarray([0.0])
            mean_offdiag_cos = 0.0
            if len(vectors) >= 2:
                sim_matrix = vectors @ vectors.T
                mask = ~np.eye(len(vectors), dtype=bool)
                mean_offdiag_cos = float(sim_matrix[mask].mean())

            results.append(
                {
                    "model_id": model_id,
                    "backend": provider.backend,
                    "status": "ok",
                    "dimension": int(stats["dimension"]),
                    "device": str(stats["device"]),
                    "total_chunks": len(chunks),
                    "cache_hits": int(stats["cache_hits"]),
                    "newly_embedded": int(stats["newly_embedded"]),
                    "latency_ms": elapsed_ms,
                    "chunks_per_second": round(len(chunks) / elapsed_s, 2),
                    "mean_l2_norm": round(float(norms.mean()), 6),
                    "mean_offdiag_cosine": round(mean_offdiag_cos, 6),
                }
            )
        except Exception as exc:
            results.append(
                {
                    "model_id": model_id,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                }
            )
    return results


__all__ = [
    "DeterministicHashingEmbeddingProvider",
    "DisabledEmbeddingProvider",
    "EmbeddingCache",
    "EmbeddingProvider",
    "SentenceTransformerEmbeddingProvider",
    "build_embedding_provider",
    "embed_chunks_incremental",
    "evaluate_embedding_models",
    "format_text_for_model",
    "get_model_prefixes",
    "resolve_embedding_device",
]
