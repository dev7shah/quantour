"""Require the deployment manifest and its verified artifacts in public mode."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Depends

from quantour.api.config import ApiSettings, get_settings
from quantour.api.errors import QuantourApiError
from quantour.core.public_bundle import (
    PUBLIC_BUNDLE_FILES,
    PUBLIC_DB,
    PUBLIC_RAG_INDEX,
    PUBLIC_RAG_PROCESSED,
    public_file_sha256,
)


def _file_key(path: Path) -> tuple[int, int, int, int]:
    if path.resolve() != path or not path.is_file():
        raise ValueError("Expected a regular bundle file")
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=16)
def _verify_manifest(manifest: Path, file_keys: tuple[tuple[int, ...], ...]) -> None:
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("data_origin") not in (
        "verified_public", "synthetic_demo",
    ):
        raise ValueError("Expected a deployable bundle manifest")
    expected = payload.get("artifact_sha256")
    if not isinstance(expected, dict) or set(expected) != {
        rel.as_posix() for rel in PUBLIC_BUNDLE_FILES
    }:
        raise ValueError("Invalid bundle artifact inventory")
    for rel in PUBLIC_BUNDLE_FILES:
        if public_file_sha256(manifest.parent / rel) != expected[rel.as_posix()]:
            raise ValueError("Bundle artifact checksum mismatch")


@lru_cache(maxsize=8)
def _read_public_json(path: Path, file_key: tuple[int, ...]) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_public_json(settings: ApiSettings, relative_path: Path) -> Any:
    """Read a generated artifact after the request's bundle integrity check."""
    if settings.deployment_mode != "public" or settings.public_snapshot_manifest_path is None:
        return None
    path = settings.public_snapshot_manifest_path.parent.resolve() / relative_path
    return _read_public_json(path, _file_key(path))


def require_public_bundle(settings: ApiSettings = Depends(get_settings)) -> None:
    if settings.deployment_mode != "public":
        return
    try:
        manifest = settings.public_snapshot_manifest_path
        if manifest is None:
            raise ValueError("Missing deployment manifest")
        root = manifest.parent.resolve()
        if (
            settings.db_path.resolve() != root / PUBLIC_DB
            or settings.rag_index_dir.resolve() != root / PUBLIC_RAG_INDEX
        ):
            raise ValueError("Public artifacts must use the deployment bundle paths")
        for rel in (Path(f"{PUBLIC_DB}.wal"), PUBLIC_RAG_PROCESSED):
            path = root / rel
            if path.exists() or path.is_symlink():
                raise ValueError("Unapproved data present in deployment bundle")
        manifest = root / manifest.name
        files = (manifest, *(root / rel for rel in PUBLIC_BUNDLE_FILES))
        _verify_manifest(manifest, tuple(_file_key(path) for path in files))
    except (OSError, ValueError, RuntimeError) as exc:
        raise QuantourApiError(
            "The public deployment bundle is unavailable or failed integrity verification.",
            status_code=503,
            code="PUBLIC_BUNDLE_UNAVAILABLE",
        ) from exc
