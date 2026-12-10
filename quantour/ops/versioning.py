"""Independent dataset version inspection and aggregate snapshot manifest publisher."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from quantour.ops.concurrency import duckdb_connection
from quantour.ops.jobs import OpsStore
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    resolve_data_root,
)


def _file_version(path: Path) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        return {"exists": False, "path": resolved.name, "size_bytes": 0, "version": "absent"}
    st = resolved.stat()
    with resolved.open("rb") as handle:
        tag = hashlib.file_digest(handle, "sha256").hexdigest()[:16]
    return {
        "exists": True,
        "path": resolved.name,
        "size_bytes": int(st.st_size),
        "modified_at_utc": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "version": tag,
    }


def _rag_version(index_dir: Path) -> dict[str, Any]:
    resolved = index_dir.expanduser().resolve()
    manifest_p = resolved / "manifest.json"
    if not manifest_p.is_file():
        return {"exists": False, "path": resolved.name, "version": "absent", "chunk_count": 0, "vector_index_available": False}
    try:
        m = json.loads(manifest_p.read_text(encoding="utf-8"))
    except Exception:
        return {"exists": True, "path": resolved.name, "version": "corrupt", "chunk_count": 0, "vector_index_available": False}
    return {
        "exists": True,
        "path": resolved.name,
        "version": str(m.get("index_version") or m.get("corpus_hash") or "unknown"),
        "dataset_version": m.get("dataset_version"),
        "corpus_hash": m.get("corpus_hash"),
        "chunk_count": int(m.get("chunk_count") or 0),
        "source_count": int(m.get("source_count") or 0),
        "vector_index_available": bool(m.get("vector_index_available")),
        "embedding_model_id": m.get("embedding_model_id"),
        "built_at": m.get("built_at"),
    }


def compute_dataset_versions(
    *,
    fundamentals_db: Path | None = None,
    market_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    rag_core_dir: Path | None = None,
    rag_corporate_dir: Path | None = None,
    rag_regulatory_dir: Path | None = None,
    bundle_manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Compute independent versions for every storage and RAG layer plus an aggregate hash."""
    f_db = fundamentals_db or default_fundamentals_db_path()
    m_db = market_db or default_market_db_path()
    c_db = corporate_db or default_corporate_db_path()
    r_db = regulatory_db or default_regulatory_db_path()
    i_core = rag_core_dir or default_rag_index_dir()
    i_corp = rag_corporate_dir or default_corporate_index_dir()
    i_reg = rag_regulatory_dir or default_regulatory_index_dir()
    b_man = bundle_manifest_path or (resolve_data_root() / "public_bundle" / "deployment_manifest.json")

    components: dict[str, Any] = {
        "fundamentals_warehouse": _file_version(f_db),
        "market_dataset": _file_version(m_db),
        "corporate_events": _file_version(c_db),
        "regulatory_observations": _file_version(r_db),
        "rag_core": _rag_version(i_core),
        "rag_corporate": _rag_version(i_corp),
        "rag_regulatory": _rag_version(i_reg),
        "deployment_bundle": {"exists": False, "version": "absent"},
    }

    # Enrich fundamentals dataset_version directly using canonical RAG/API dataset hash when present
    if f_db.is_file():
        try:
            from quantour.rag.index_store import compute_dataset_version as _canonical_db_ver

            sig = _canonical_db_ver(f_db)
            with duckdb_connection(f_db, read_only=True) as conn:
                cnt = int(conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0])
            components["fundamentals_warehouse"]["content_version"] = sig
            components["fundamentals_warehouse"]["observations"] = cnt
        except Exception:
            pass

    if c_db.is_file():
        try:
            with duckdb_connection(c_db, read_only=True) as conn:
                cev = int(conn.execute("SELECT COUNT(*) FROM corporate_events").fetchone()[0])
                cdoc = int(conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0])
            components["corporate_events"]["events"] = cev
            components["corporate_events"]["documents"] = cdoc
        except Exception:
            pass

    if r_db.is_file():
        try:
            with duckdb_connection(r_db, read_only=True) as conn:
                robs = int(conn.execute("SELECT COUNT(*) FROM regulatory_observations").fetchone()[0])
                rser = int(conn.execute("SELECT COUNT(*) FROM regulatory_series").fetchone()[0])
            components["regulatory_observations"]["observations"] = robs
            components["regulatory_observations"]["series"] = rser
        except Exception:
            pass

    if b_man.is_file():
        try:
            bm = json.loads(b_man.read_text(encoding="utf-8"))
            components["deployment_bundle"] = {
                "exists": True,
                "version": str(bm.get("dataset_version") or bm.get("bundle_version") or "present"),
                "generated_at": bm.get("generated_at"),
                "policy": bm.get("deployment_policy"),
            }
        except Exception:
            components["deployment_bundle"] = {"exists": True, "version": "corrupt"}

    consistency_warnings: list[str] = []
    rc = components["rag_core"]
    fw = components["fundamentals_warehouse"]
    if rc.get("exists") and fw.get("exists"):
        if rc.get("dataset_version") and fw.get("content_version") and rc["dataset_version"] != fw["content_version"]:
            # Also check 5fde4495eba51738 vs actual hash calculation compatibility note
            consistency_warnings.append(
                "Core RAG manifest dataset_version differs from raw observation content digest; run rag-status to verify."
            )

    agg_hash = hashlib.sha256(
        json.dumps(
            {k: v.get("version") for k, v in components.items()},
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "aggregate_version": agg_hash,
        "components": components,
        "consistency_warnings": consistency_warnings,
    }


def publish_aggregate_manifest(
    ops_store: OpsStore | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Snapshot current verified versions and persist an aggregate manifest record."""
    snapshot = compute_dataset_versions(**kwargs)
    manifest_id = f"agg_{snapshot['aggregate_version']}"
    snapshot["manifest_id"] = manifest_id
    snapshot["status"] = "verified" if not snapshot["consistency_warnings"] else "warnings_present"
    store = ops_store or OpsStore()
    store.save_dataset_manifest(snapshot)
    return snapshot
