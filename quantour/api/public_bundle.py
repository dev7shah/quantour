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
    PUBLIC_CORPORATE_DB,
    PUBLIC_DB,
    PUBLIC_RAG_INDEX,
    PUBLIC_RAG_PROCESSED,
    PUBLIC_REGULATORY_DB,
    PUBLIC_REGULATORY_RAG_INDEX,
    public_file_sha256,
)


def _file_key(path: Path) -> tuple[int, int, int, int]:
    if path.resolve() != path or not path.is_file():
        raise ValueError("Expected a regular bundle file")
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=256)
def _verify_file_digest(path: Path, file_key: tuple[int, ...], digest: str) -> None:
    if public_file_sha256(path) != digest:
        raise ValueError(f"Bundle artifact checksum mismatch: {path.name}")


def _verify_manifest(manifest: Path, expected_policy: str) -> None:
    payload = _read_public_json(manifest, _file_key(manifest))
    data_origin = payload.get("data_origin") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or data_origin not in (
        "owner_full_data",
        "verified_public",
        "synthetic_demo",
    ):
        raise ValueError("Expected a deployable bundle manifest")
    if expected_policy == "strict_licensing" and (
        data_origin == "owner_full_data"
        or payload.get("regulatory_data_origin") == "owner_full_data"
        or payload.get("corporate_data_origin") == "owner_full_data"
    ):
        raise ValueError("Strict licensing mode cannot serve an owner_full_data bundle")
    expected = payload.get("artifact_sha256")
    if not isinstance(expected, dict) or set(expected) != {
        rel.as_posix() for rel in PUBLIC_BUNDLE_FILES
    }:
        raise ValueError("Invalid bundle artifact inventory")
    optional = payload.get("optional_artifact_sha256")
    if optional is None:
        optional = {}
    if not isinstance(optional, dict) or expected.keys() & optional.keys():
        raise ValueError("Invalid optional bundle artifact inventory")

    for rel_str, digest in (expected | optional).items():
        rel = Path(rel_str)
        if rel.is_absolute() or ".." in rel.parts or not isinstance(digest, str):
            raise ValueError(f"Invalid bundle artifact entry: {rel_str!r}")
        target = manifest.parent / rel
        _verify_file_digest(target, _file_key(target), digest)


@lru_cache(maxsize=8)
def _read_public_json(path: Path, file_key: tuple[int, ...]) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_public_json(settings: ApiSettings, relative_path: Path) -> Any:
    """Read a generated artifact after the request's bundle integrity check."""
    if settings.deployment_mode != "public" or settings.public_snapshot_manifest_path is None:
        return None
    path = settings.public_snapshot_manifest_path.parent.resolve() / relative_path
    return _read_public_json(path, _file_key(path))


def read_public_manifest(settings: ApiSettings) -> dict[str, Any] | None:
    """Safely read the deployment manifest when running in public mode."""
    if settings.deployment_mode != "public" or settings.public_snapshot_manifest_path is None:
        return None
    manifest = settings.public_snapshot_manifest_path.resolve()
    try:
        payload = _read_public_json(manifest, _file_key(manifest))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, RuntimeError):
        return None


def is_synthetic_public_bundle(settings: ApiSettings) -> bool:
    """Return True only when the active public deployment bundle is explicitly synthetic_demo."""
    manifest = read_public_manifest(settings)
    if isinstance(manifest, dict):
        return manifest.get("is_synthetic_demo") is True or manifest.get("data_origin") == "synthetic_demo"
    return False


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
        _verify_manifest(manifest, settings.deployment_policy)
        payload = _read_public_json(manifest, _file_key(manifest))
        corporate_db = root / PUBLIC_CORPORATE_DB
        corporate_wal = root / f"{PUBLIC_CORPORATE_DB}.wal"
        corporate_packaged = PUBLIC_CORPORATE_DB.as_posix() in (payload.get("optional_artifact_sha256") or {})
        if corporate_wal.exists() or corporate_wal.is_symlink():
            raise ValueError("Unexpected corporate database sidecar")
        if corporate_packaged:
            if (
                settings.deployment_policy != "owner_full_data"
                or payload.get("data_origin") != "owner_full_data"
                or payload.get("corporate_data_origin") != "owner_full_data"
                or settings.corporate_db_path.resolve() != corporate_db
            ):
                raise ValueError("Invalid corporate snapshot configuration")
        elif (
            payload.get("corporate_data_origin") == "owner_full_data"
            or corporate_db.exists()
            or corporate_db.is_symlink()
            or settings.corporate_db_path.exists()
        ):
            raise ValueError("Corporate database missing from the verified inventory")
        if settings.deployment_policy == "strict_licensing":
            reg_is_synth = (
                isinstance(payload, dict)
                and payload.get("regulatory_data_origin") == "synthetic_demo"
                and payload.get("data_origin") == "synthetic_demo"
            )
            if not reg_is_synth:
                for reg_rel in (PUBLIC_REGULATORY_DB, Path(f"{PUBLIC_REGULATORY_DB}.wal"), PUBLIC_REGULATORY_RAG_INDEX):
                    reg_path = root / reg_rel
                    if reg_path.exists() or reg_path.is_symlink():
                        raise ValueError("Unapproved regulatory artifact present under strict_licensing policy")
    except (OSError, ValueError, RuntimeError) as exc:
        raise QuantourApiError(
            "The public deployment bundle is unavailable or failed integrity verification.",
            status_code=503,
            code="PUBLIC_BUNDLE_UNAVAILABLE",
        ) from exc
