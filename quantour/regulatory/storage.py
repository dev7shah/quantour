"""Isolated DuckDB persistence layer for Quantour Part 3 Regulatory & Macroeconomic Intelligence."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator

import duckdb

from quantour.regulatory.models import (
    MonetaryPolicyEventRecord,
    RegulatoryDocumentRecord,
    RegulatoryObservationRecord,
    RegulatorySeriesSpec,
)
from quantour.ops.concurrency import duckdb_connection, get_path_lock
from quantour.ops.paths import default_regulatory_cache_dir, default_regulatory_db_path
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGULATORY_DB_PATH = default_regulatory_db_path()
DEFAULT_REGULATORY_DOCS_DIR = default_regulatory_cache_dir() / "docs"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS regulatory_series (
    series_id VARCHAR PRIMARY KEY,
    official_series_id VARCHAR NOT NULL,
    display_name VARCHAR NOT NULL,
    description VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    sub_category VARCHAR NOT NULL,
    institution VARCHAR NOT NULL,
    provider_id VARCHAR NOT NULL,
    observation_frequency VARCHAR NOT NULL,
    expected_publication_frequency VARCHAR NOT NULL,
    original_unit VARCHAR NOT NULL,
    canonical_unit VARCHAR NOT NULL,
    unit_scale DOUBLE NOT NULL,
    currency VARCHAR,
    geographic_scope VARCHAR NOT NULL,
    reporting_scope VARCHAR NOT NULL,
    seasonal_adjustment VARCHAR NOT NULL,
    aggregation_semantics VARCHAR NOT NULL,
    stock_or_flow VARCHAR NOT NULL,
    sign_convention VARCHAR,
    hierarchy_parent_id VARCHAR,
    hierarchy_level INTEGER NOT NULL,
    is_rollup_parent BOOLEAN NOT NULL,
    historical_coverage VARCHAR NOT NULL,
    expected_lag_days INTEGER NOT NULL,
    methodology_version VARCHAR NOT NULL,
    source_url VARCHAR NOT NULL,
    revision_policy VARCHAR NOT NULL,
    deployment_eligible BOOLEAN NOT NULL,
    notes VARCHAR,
    updated_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS regulatory_observations (
    observation_id VARCHAR PRIMARY KEY,
    series_id VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    observation_date DATE NOT NULL,
    period_id VARCHAR NOT NULL,
    observation_frequency VARCHAR NOT NULL,
    entity_scope VARCHAR NOT NULL,
    operator_id VARCHAR,
    geography_id VARCHAR NOT NULL,
    access_technology VARCHAR,
    reporting_scope VARCHAR NOT NULL,
    original_value DOUBLE,
    canonical_value DOUBLE,
    original_unit VARCHAR NOT NULL,
    canonical_unit VARCHAR NOT NULL,
    scaling_factor DOUBLE NOT NULL,
    sign_convention VARCHAR,
    publication_date DATE,
    acquired_at_utc TIMESTAMPTZ NOT NULL,
    source_institution VARCHAR NOT NULL,
    source_provider VARCHAR NOT NULL,
    source_url VARCHAR NOT NULL,
    source_document_id VARCHAR,
    source_page_number INTEGER,
    table_reference VARCHAR,
    methodology_version VARCHAR NOT NULL,
    revision_number INTEGER NOT NULL,
    revision_status VARCHAR NOT NULL,
    is_latest_revision BOOLEAN NOT NULL,
    validation_status VARCHAR NOT NULL,
    quarantine_reason VARCHAR,
    checksum_sha256 VARCHAR,
    metadata_json VARCHAR NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reg_obs_series_date
    ON regulatory_observations(series_id, observation_date);
CREATE INDEX IF NOT EXISTS idx_reg_obs_cat_date
    ON regulatory_observations(category, observation_date);
CREATE INDEX IF NOT EXISTS idx_reg_obs_op_scope
    ON regulatory_observations(operator_id, reporting_scope, observation_date);

CREATE TABLE IF NOT EXISTS regulatory_observation_revisions (
    revision_id VARCHAR PRIMARY KEY,
    observation_id VARCHAR NOT NULL,
    series_id VARCHAR NOT NULL,
    observation_date DATE NOT NULL,
    reporting_scope VARCHAR NOT NULL,
    operator_id VARCHAR,
    previous_value DOUBLE,
    new_value DOUBLE,
    previous_source_url VARCHAR,
    new_source_url VARCHAR,
    revision_number INTEGER NOT NULL,
    revision_reason VARCHAR NOT NULL,
    recorded_at_utc TIMESTAMPTZ NOT NULL,
    previous_original_value DOUBLE,
    new_original_value DOUBLE,
    previous_publication_date DATE,
    new_publication_date DATE,
    previous_source_provider VARCHAR,
    new_source_provider VARCHAR,
    previous_source_document_id VARCHAR,
    new_source_document_id VARCHAR,
    previous_checksum_sha256 VARCHAR,
    new_checksum_sha256 VARCHAR
);

CREATE TABLE IF NOT EXISTS monetary_policy_events (
    event_id VARCHAR PRIMARY KEY,
    meeting_reference VARCHAR,
    event_type VARCHAR NOT NULL,
    policy_instrument VARCHAR NOT NULL,
    announcement_date DATE NOT NULL,
    effective_date DATE NOT NULL,
    previous_rate DOUBLE,
    new_rate DOUBLE,
    change_bps DOUBLE,
    stance VARCHAR,
    confirmation_status VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    summary VARCHAR NOT NULL,
    source_institution VARCHAR NOT NULL,
    source_url VARCHAR NOT NULL,
    pdf_url VARCHAR,
    document_id VARCHAR,
    checksum_sha256 VARCHAR,
    revision_status VARCHAR NOT NULL,
    acquired_at_utc TIMESTAMPTZ NOT NULL,
    metadata_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS regulatory_documents (
    document_id VARCHAR PRIMARY KEY,
    provider VARCHAR NOT NULL,
    institution VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    document_type VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    period_id VARCHAR,
    publication_date DATE,
    source_url VARCHAR NOT NULL,
    local_path VARCHAR,
    sha256 VARCHAR,
    file_size_bytes BIGINT,
    page_count INTEGER,
    lifecycle_status VARCHAR NOT NULL,
    methodology_version VARCHAR NOT NULL,
    error_message VARCHAR,
    updated_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS regulatory_acquisition_cursors (
    provider_id VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    cursor_date DATE,
    cursor_timestamp_utc TIMESTAMPTZ NOT NULL,
    last_success_utc TIMESTAMPTZ,
    last_error VARCHAR,
    records_total INTEGER NOT NULL,
    PRIMARY KEY (provider_id, category)
);

CREATE TABLE IF NOT EXISTS regulatory_acquisition_runs (
    run_id VARCHAR PRIMARY KEY,
    operation VARCHAR NOT NULL,
    provider_id VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    observations_upserted INTEGER NOT NULL,
    revisions_recorded INTEGER NOT NULL,
    events_upserted INTEGER NOT NULL,
    documents_registered INTEGER NOT NULL,
    started_at_utc TIMESTAMPTZ NOT NULL,
    finished_at_utc TIMESTAMPTZ NOT NULL,
    error_message VARCHAR,
    details_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS regulatory_quality_events (
    quality_event_id VARCHAR PRIMARY KEY,
    series_id VARCHAR,
    category VARCHAR NOT NULL,
    provider_id VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    event_type VARCHAR NOT NULL,
    message VARCHAR NOT NULL,
    details_json VARCHAR NOT NULL,
    created_at_utc TIMESTAMPTZ NOT NULL
);
"""


def resolve_regulatory_db_path(explicit: Path | str | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    env_val = os.getenv("QUANTOUR_REGULATORY_DB_PATH")
    if env_val:
        return Path(env_val)
    return default_regulatory_db_path()


def _lock_for(db_path: Path) -> threading.RLock:
    return get_path_lock(db_path)


class RegulatoryStore:
    """Thread-safe DuckDB repository for all Part 3 regulatory & macroeconomic datasets."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        read_only: bool = False,
        registry: RegulatoryRegistry | None = None,
    ) -> None:
        self.db_path = resolve_regulatory_db_path(db_path)
        self.read_only = read_only
        self.registry = registry or get_regulatory_registry()
        self._schema_ready = False
        self._thread_local = threading.local()
        self._rev_col_cache: dict[tuple[str, int, int], bool] = {}

    def exists(self) -> bool:
        return self.db_path.is_file()

    @contextmanager
    def read_session(self) -> Iterator[duckdb.DuckDBPyConnection | None]:
        """Reuse a single read-only DuckDB connection across sequential queries on the same thread."""
        existing = getattr(self._thread_local, "ro_conn", None)
        if existing is not None:
            yield existing
            return
        if not self.exists():
            yield None
            return
        with self._connect(write=False) as conn:
            self._thread_local.ro_conn = conn
            try:
                yield conn
            finally:
                self._thread_local.ro_conn = None

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
        if write and self.read_only:
            raise PermissionError("RegulatoryStore is opened read-only; write rejected.")
        if not write:
            cached = getattr(self._thread_local, "ro_conn", None)
            if cached is not None:
                yield cached
                return
        if not self.read_only and not self.db_path.is_file():
            with duckdb_connection(self.db_path, read_only=False, retries=8) as init_conn:
                init_conn.execute(_SCHEMA_SQL)
                self._ensure_revision_columns(init_conn)
                self._schema_ready = True
        use_ro = self.read_only or (not write and self.db_path.is_file())
        with duckdb_connection(self.db_path, read_only=use_ro, retries=8) as conn:
            if not use_ro and not self._schema_ready:
                conn.execute(_SCHEMA_SQL)
                self._ensure_revision_columns(conn)
                self._schema_ready = True
            yield conn

    @staticmethod
    def _ensure_revision_columns(conn: duckdb.DuckDBPyConnection) -> None:
        for col_def in (
            "previous_original_value DOUBLE",
            "new_original_value DOUBLE",
            "previous_publication_date DATE",
            "new_publication_date DATE",
            "previous_source_provider VARCHAR",
            "new_source_provider VARCHAR",
            "previous_source_document_id VARCHAR",
            "new_source_document_id VARCHAR",
            "previous_checksum_sha256 VARCHAR",
            "new_checksum_sha256 VARCHAR",
        ):
            conn.execute(f"ALTER TABLE regulatory_observation_revisions ADD COLUMN IF NOT EXISTS {col_def}")

    def ensure_initialized(self) -> None:
        if self.read_only:
            if not self.exists():
                raise FileNotFoundError(f"Regulatory DuckDB does not exist at {self.db_path}")
            return
        now = datetime.now(UTC)
        with self._connect(write=True) as conn:
            conn.execute(_SCHEMA_SQL)
            self._ensure_revision_columns(conn)
            rows = []
            for spec in self.registry.list_series():
                rows.append(
                    [
                        spec.series_id,
                        spec.official_series_id,
                        spec.display_name,
                        spec.description,
                        spec.category,
                        spec.sub_category,
                        spec.institution,
                        spec.provider_id,
                        spec.observation_frequency,
                        spec.expected_publication_frequency,
                        spec.original_unit,
                        spec.canonical_unit,
                        spec.unit_scale,
                        spec.currency,
                        spec.geographic_scope,
                        spec.reporting_scope,
                        spec.seasonal_adjustment,
                        spec.aggregation_semantics,
                        spec.stock_or_flow,
                        spec.sign_convention,
                        spec.hierarchy_parent_id,
                        spec.hierarchy_level,
                        spec.is_rollup_parent,
                        spec.historical_coverage,
                        spec.expected_lag_days,
                        spec.methodology_version,
                        spec.source_url,
                        spec.revision_policy,
                        spec.deployment_eligible,
                        spec.notes,
                        now,
                    ]
                )
            if rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO regulatory_series VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    rows,
                )

    def upsert_observations(self, records: list[RegulatoryObservationRecord]) -> dict[str, int]:
        if not records:
            return {"upserted": 0, "revisions_recorded": 0}
        # Group by observation_id and order chronologically by publication_date so mixed-order
        # batches apply oldest -> newest without letting stale releases overwrite newer ones.
        grouped: dict[str, list[RegulatoryObservationRecord]] = {}
        for rec in records:
            grouped.setdefault(rec.observation_id, []).append(rec)
        for obs_id, batch in grouped.items():
            if len(batch) > 1:
                grouped[obs_id] = sorted(batch, key=lambda r: r.publication_date or date.min)

        def _same_val(a: float | None, b: float | None) -> bool:
            if a is None and b is None:
                return True
            if a is None or b is None:
                return False
            return abs(float(a) - float(b)) <= 1e-6

        def _from_rec(r: RegulatoryObservationRecord) -> dict[str, Any]:
            return {
                "series_id": r.series_id,
                "observation_date": r.observation_date,
                "reporting_scope": r.reporting_scope,
                "operator_id": r.operator_id,
                "val": r.canonical_value,
                "orig": r.original_value,
                "pub_date": r.publication_date,
                "url": r.source_url,
                "provider": r.source_provider,
                "doc_id": r.source_document_id,
                "checksum": r.checksum_sha256,
            }

        revisions_logged = 0
        now = datetime.now(UTC)

        with self._connect(write=True) as conn:
            # Closing the connection rolls back uncommitted changes on failure.
            conn.begin()
            obs_ids = list(grouped.keys())
            existing_map: dict[str, dict[str, Any]] = {}
            rev_rows_by_id: dict[str, list[dict[str, Any]]] = {}
            for chunk_start in range(0, len(obs_ids), 500):
                chunk = obs_ids[chunk_start : chunk_start + 500]
                ph = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"""
                    SELECT observation_id, series_id, observation_date, reporting_scope, operator_id,
                           canonical_value, original_value, revision_number, revision_status,
                           publication_date, source_url, source_provider, source_document_id, checksum_sha256
                    FROM regulatory_observations
                    WHERE observation_id IN ({ph})
                    """,
                    chunk,
                ).fetchall():
                    existing_map[row[0]] = {
                        "series_id": row[1],
                        "observation_date": row[2],
                        "reporting_scope": row[3],
                        "operator_id": row[4],
                        "val": row[5],
                        "orig": row[6],
                        "revision_number": int(row[7]),
                        "revision_status": str(row[8]),
                        "pub_date": row[9],
                        "url": row[10],
                        "provider": row[11],
                        "doc_id": row[12],
                        "checksum": row[13],
                    }
                for hrow in conn.execute(
                    f"""
                    SELECT observation_id, series_id, observation_date, reporting_scope, operator_id,
                           previous_value, previous_original_value, previous_publication_date,
                           previous_source_url, previous_source_provider,
                           previous_source_document_id, previous_checksum_sha256
                    FROM regulatory_observation_revisions
                    WHERE observation_id IN ({ph})
                    ORDER BY revision_number ASC
                    """,
                    chunk,
                ).fetchall():
                    rev_rows_by_id.setdefault(hrow[0], []).append(
                        {
                            "series_id": hrow[1],
                            "observation_date": hrow[2],
                            "reporting_scope": hrow[3],
                            "operator_id": hrow[4],
                            "val": hrow[5],
                            "orig": hrow[6],
                            "pub_date": hrow[7],
                            "url": hrow[8],
                            "provider": hrow[9],
                            "doc_id": hrow[10],
                            "checksum": hrow[11],
                        }
                    )

            rebuild_rev_timelines: dict[str, list[dict[str, Any]]] = {}
            upsert_rows = []
            rev_bump_updates: list[tuple[int, str, str]] = []

            for obs_id, batch in grouped.items():
                db_state = existing_map.get(obs_id)
                prior_revs = rev_rows_by_id.get(obs_id, [])
                timeline: list[dict[str, Any]] = []
                if db_state is not None:
                    timeline.extend(prior_revs)
                    timeline.append(db_state)

                curr_rec: RegulatoryObservationRecord | None = None
                emit_obs_upsert = False
                revs_modified = False
                db_still_active = db_state is not None

                for rec in batch:
                    if not timeline:
                        timeline.append(_from_rec(rec))
                        curr_rec = rec
                        emit_obs_upsert = True
                        continue

                    latest = timeline[-1]
                    in_pub = rec.publication_date
                    lat_pub = latest["pub_date"]

                    # Out-of-order older or middle release: insert into chronological timeline
                    # without overwriting the active latest value or publication_date.
                    if in_pub is not None and lat_pub is not None and in_pub < lat_pub:
                        already_present = any(
                            v["pub_date"] == in_pub and _same_val(v["val"], rec.canonical_value)
                            for v in timeline
                        )
                        if already_present:
                            continue
                        ins_idx = len(timeline)
                        for idx, v in enumerate(timeline):
                            vp = v["pub_date"]
                            if vp is not None and vp > in_pub:
                                ins_idx = idx
                                break
                        timeline.insert(ins_idx, _from_rec(rec))
                        revisions_logged += 1
                        revs_modified = True
                        if curr_rec is not None:
                            new_rev = max(curr_rec.revision_number, len(timeline))
                            curr_rec = curr_rec.model_copy(
                                update={"revision_number": new_rev, "revision_status": "revised"}
                            )
                        elif db_still_active:
                            new_rev = max(int(db_state["revision_number"]), len(timeline))
                            rev_bump_updates.append((new_rev, "revised", obs_id))
                        continue

                    # Same or newer release date (or publication_date absent)
                    if not _same_val(latest["val"], rec.canonical_value):
                        timeline.append(_from_rec(rec))
                        revisions_logged += 1
                        revs_modified = True
                        curr_rec = rec
                        db_still_active = False
                        emit_obs_upsert = True
                    else:
                        # Unrevised value replayed: keep earlier publication_date and revised status if revised before
                        if in_pub is not None and lat_pub is not None:
                            latest["pub_date"] = min(lat_pub, in_pub)
                        else:
                            latest["pub_date"] = lat_pub or in_pub
                        curr_rec = rec
                        db_still_active = False
                        emit_obs_upsert = True

                if revs_modified and len(timeline) >= 2:
                    rebuild_rev_timelines[obs_id] = timeline

                if emit_obs_upsert and curr_rec is not None:
                    latest = timeline[-1]
                    eff_rev_num = max(curr_rec.revision_number, len(timeline))
                    eff_status = "revised" if len(timeline) > 1 else curr_rec.revision_status
                    upsert_rows.append(
                        [
                            curr_rec.observation_id,
                            curr_rec.series_id,
                            curr_rec.category,
                            curr_rec.observation_date,
                            curr_rec.period_id,
                            curr_rec.observation_frequency,
                            curr_rec.entity_scope,
                            curr_rec.operator_id,
                            curr_rec.geography_id,
                            curr_rec.access_technology,
                            curr_rec.reporting_scope,
                            curr_rec.original_value,
                            curr_rec.canonical_value,
                            curr_rec.original_unit,
                            curr_rec.canonical_unit,
                            curr_rec.scaling_factor,
                            curr_rec.sign_convention,
                            latest["pub_date"],
                            curr_rec.acquired_at_utc,
                            curr_rec.source_institution,
                            curr_rec.source_provider,
                            curr_rec.source_url,
                            curr_rec.source_document_id,
                            curr_rec.source_page_number,
                            curr_rec.table_reference,
                            curr_rec.methodology_version,
                            eff_rev_num,
                            eff_status,
                            curr_rec.is_latest_revision,
                            curr_rec.validation_status,
                            curr_rec.quarantine_reason,
                            curr_rec.checksum_sha256,
                            json.dumps(curr_rec.metadata, ensure_ascii=False, default=str),
                        ]
                    )

            if rebuild_rev_timelines:
                mod_ids = list(rebuild_rev_timelines.keys())
                for chunk_start in range(0, len(mod_ids), 500):
                    chunk = mod_ids[chunk_start : chunk_start + 500]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM regulatory_observation_revisions WHERE observation_id IN ({ph})",
                        chunk,
                    )
                rev_rows = []
                for obs_id, timeline in rebuild_rev_timelines.items():
                    for idx in range(1, len(timeline)):
                        prev_v = timeline[idx - 1]
                        new_v = timeline[idx]
                        rev_num = idx + 1
                        rev_rows.append(
                            [
                                f"regrev_{obs_id}_{rev_num}",
                                obs_id,
                                new_v["series_id"],
                                new_v["observation_date"],
                                new_v["reporting_scope"],
                                new_v["operator_id"],
                                prev_v["val"],
                                new_v["val"],
                                prev_v["url"],
                                new_v["url"],
                                rev_num,
                                f"Updated official value ({prev_v['val']} -> {new_v['val']})",
                                now,
                                prev_v["orig"],
                                new_v["orig"],
                                prev_v["pub_date"],
                                new_v["pub_date"],
                                prev_v["provider"],
                                new_v["provider"],
                                prev_v["doc_id"],
                                new_v["doc_id"],
                                prev_v["checksum"],
                                new_v["checksum"],
                            ]
                        )
                if rev_rows:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO regulatory_observation_revisions (
                            revision_id, observation_id, series_id, observation_date, reporting_scope,
                            operator_id, previous_value, new_value, previous_source_url, new_source_url,
                            revision_number, revision_reason, recorded_at_utc,
                            previous_original_value, new_original_value,
                            previous_publication_date, new_publication_date,
                            previous_source_provider, new_source_provider,
                            previous_source_document_id, new_source_document_id,
                            previous_checksum_sha256, new_checksum_sha256
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rev_rows,
                    )
            if rev_bump_updates:
                # Keep latest revision_number consistent even when multiple middle backfills happen in sequence
                latest_bumps: dict[str, tuple[int, str]] = {}
                for r_num, r_stat, oid in rev_bump_updates:
                    latest_bumps[oid] = (r_num, r_stat)
                conn.executemany(
                    "UPDATE regulatory_observations SET revision_number = ?, revision_status = ? WHERE observation_id = ?",
                    [(v[0], v[1], k) for k, v in latest_bumps.items()],
                )
            if upsert_rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO regulatory_observations VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    upsert_rows,
                )
            conn.commit()
        return {"upserted": len(upsert_rows), "revisions_recorded": revisions_logged}

    def upsert_policy_events(self, events: list[MonetaryPolicyEventRecord]) -> int:
        if not events:
            return 0
        rows = [
            [
                e.event_id,
                e.meeting_reference,
                e.event_type,
                e.policy_instrument,
                e.announcement_date,
                e.effective_date,
                e.previous_rate,
                e.new_rate,
                e.change_bps,
                e.stance,
                e.confirmation_status,
                e.title,
                e.summary,
                e.source_institution,
                e.source_url,
                e.pdf_url,
                e.document_id,
                e.checksum_sha256,
                e.revision_status,
                e.acquired_at_utc,
                json.dumps(e.metadata, ensure_ascii=False, default=str),
            ]
            for e in {ev.event_id: ev for ev in events}.values()
        ]
        with self._connect(write=True) as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO monetary_policy_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def upsert_documents(self, docs: list[RegulatoryDocumentRecord]) -> int:
        if not docs:
            return 0
        rows = [
            [
                d.document_id,
                d.provider,
                d.institution,
                d.category,
                d.document_type,
                d.title,
                d.period_id,
                d.publication_date,
                d.source_url,
                d.local_path,
                d.sha256,
                d.file_size_bytes,
                d.page_count,
                d.lifecycle_status,
                d.methodology_version,
                d.error_message,
                d.updated_at_utc,
            ]
            for d in {doc.document_id: doc for doc in docs}.values()
        ]
        with self._connect(write=True) as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO regulatory_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def update_cursor(
        self,
        provider_id: str,
        category: str,
        *,
        cursor_date: date | None,
        records_total: int,
        last_error: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO regulatory_acquisition_cursors VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider_id, category) DO UPDATE SET
                    cursor_date = COALESCE(excluded.cursor_date, regulatory_acquisition_cursors.cursor_date),
                    cursor_timestamp_utc = excluded.cursor_timestamp_utc,
                    last_success_utc = CASE WHEN excluded.last_error IS NULL THEN excluded.last_success_utc ELSE regulatory_acquisition_cursors.last_success_utc END,
                    last_error = excluded.last_error,
                    records_total = GREATEST(regulatory_acquisition_cursors.records_total, excluded.records_total)
                """,
                [provider_id, category, cursor_date, now, now if last_error is None else None, last_error, records_total],
            )

    def get_cursor(self, provider_id: str, category: str) -> date | None:
        if not self.exists():
            return None
        with self._connect(write=False) as conn:
            row = conn.execute(
                "SELECT cursor_date FROM regulatory_acquisition_cursors WHERE provider_id = ? AND category = ?",
                [provider_id, category],
            ).fetchone()
            return row[0] if row else None

    def record_run(
        self,
        *,
        run_id: str,
        operation: str,
        provider_id: str,
        category: str,
        status: str,
        observations_upserted: int,
        revisions_recorded: int,
        events_upserted: int,
        documents_registered: int,
        started_at_utc: datetime,
        error_message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO regulatory_acquisition_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    run_id,
                    operation,
                    provider_id,
                    category,
                    status,
                    observations_upserted,
                    revisions_recorded,
                    events_upserted,
                    documents_registered,
                    started_at_utc,
                    datetime.now(UTC),
                    error_message,
                    json.dumps(details or {}, ensure_ascii=False, default=str),
                ],
            )

    def record_quality_event(
        self,
        *,
        quality_event_id: str,
        category: str,
        provider_id: str,
        severity: str,
        event_type: str,
        message: str,
        series_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO regulatory_quality_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    quality_event_id,
                    series_id,
                    category,
                    provider_id,
                    severity,
                    event_type,
                    message,
                    json.dumps(details or {}, ensure_ascii=False, default=str),
                    datetime.now(UTC),
                ],
            )

    def query_observations(
        self,
        *,
        series_id: str | list[str] | None = None,
        category: str | None = None,
        operator_id: str | None = None,
        geography_id: str | None = None,
        reporting_scope: str | None = None,
        frequency: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        as_of_date: date | None = None,
        include_quarantined: bool = False,
        limit: int = 500,
        offset: int = 0,
        ascending: bool = True,
    ) -> tuple[list[dict[str, Any]], int]:
        if not self.exists():
            return [], 0
        clauses = ["1 = 1"]
        params: list[Any] = []
        if series_id is not None:
            if isinstance(series_id, list):
                if not series_id:
                    return [], 0
                ph = ",".join("?" for _ in series_id)
                clauses.append(f"series_id IN ({ph})")
                params.extend(series_id)
            else:
                clauses.append("series_id = ?")
                params.append(series_id)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if operator_id:
            clauses.append("operator_id = ?")
            params.append(operator_id)
        if geography_id:
            clauses.append("geography_id = ?")
            params.append(geography_id)
        if reporting_scope:
            clauses.append("reporting_scope = ?")
            params.append(reporting_scope)
        if frequency:
            clauses.append("observation_frequency = ?")
            params.append(frequency)
        if start_date:
            clauses.append("observation_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("observation_date <= ?")
            params.append(end_date)
        if as_of_date:
            # Point-in-time availability filter: exclude observation periods after `as_of_date`
            # and reconstruct pre-revision values when a later revision overwrote an earlier release.
            clauses.append("observation_date <= ?")
            params.append(as_of_date)
        if not include_quarantined:
            clauses.append("validation_status IN ('valid', 'needs_review')")

        where_sql = " AND ".join(clauses)
        order_dir = "ASC" if ascending else "DESC"
        with self._connect(write=False) as conn:
            fetch_limit = max(1, int(limit)) + 1
            if as_of_date:
                try:
                    st = self.db_path.stat()
                    cache_key = (str(self.db_path), int(st.st_size), int(st.st_mtime_ns))
                except OSError:
                    cache_key = None
                has_prev_pub = self._rev_col_cache.get(cache_key) if cache_key is not None else None
                if has_prev_pub is None:
                    rev_cols = {
                        str(r[1]) for r in conn.execute("PRAGMA table_info('regulatory_observation_revisions')").fetchall()
                    }
                    has_prev_pub = "previous_publication_date" in rev_cols
                    if cache_key is not None:
                        self._rev_col_cache[cache_key] = has_prev_pub
                if has_prev_pub:
                    cte_sql = f"""
                    WITH base AS (
                        SELECT *
                        FROM regulatory_observations
                        WHERE {where_sql}
                    ),
                    pit_rev AS (
                        SELECT
                            r.observation_id,
                            r.previous_value,
                            r.previous_original_value,
                            r.previous_publication_date,
                            r.previous_source_url,
                            r.previous_source_provider,
                            r.previous_source_document_id,
                            r.previous_checksum_sha256,
                            (r.revision_number - 1) AS prev_rev_number,
                            ROW_NUMBER() OVER (PARTITION BY r.observation_id ORDER BY r.revision_number DESC) AS rn
                        FROM regulatory_observation_revisions r
                        JOIN base b ON r.observation_id = b.observation_id
                        WHERE b.publication_date IS NOT NULL
                          AND b.publication_date > ?
                          AND COALESCE(r.previous_publication_date, b.observation_date) <= ?
                    ),
                    resolved AS (
                        SELECT
                            b.observation_id,
                            b.series_id,
                            b.category,
                            b.observation_date,
                            b.period_id,
                            b.observation_frequency,
                            b.entity_scope,
                            b.operator_id,
                            b.geography_id,
                            b.access_technology,
                            b.reporting_scope,
                            CASE
                                WHEN pr.observation_id IS NOT NULL THEN COALESCE(
                                    pr.previous_original_value,
                                    pr.previous_value / NULLIF(b.scaling_factor, 0),
                                    b.original_value
                                )
                                ELSE b.original_value
                            END AS original_value,
                            CASE WHEN pr.observation_id IS NOT NULL THEN pr.previous_value ELSE b.canonical_value END AS canonical_value,
                            b.original_unit,
                            b.canonical_unit,
                            b.scaling_factor,
                            b.sign_convention,
                            CASE WHEN pr.observation_id IS NOT NULL THEN pr.previous_publication_date ELSE b.publication_date END AS publication_date,
                            b.acquired_at_utc,
                            b.source_institution,
                            CASE WHEN pr.observation_id IS NOT NULL AND pr.previous_source_provider IS NOT NULL THEN pr.previous_source_provider ELSE b.source_provider END AS source_provider,
                            CASE WHEN pr.observation_id IS NOT NULL AND pr.previous_source_url IS NOT NULL THEN pr.previous_source_url ELSE b.source_url END AS source_url,
                            CASE WHEN pr.observation_id IS NOT NULL AND pr.previous_source_document_id IS NOT NULL THEN pr.previous_source_document_id ELSE b.source_document_id END AS source_document_id,
                            b.source_page_number,
                            b.table_reference,
                            b.methodology_version,
                            CASE WHEN pr.observation_id IS NOT NULL THEN pr.prev_rev_number ELSE b.revision_number END AS revision_number,
                            CASE
                                WHEN pr.observation_id IS NOT NULL THEN CASE WHEN pr.prev_rev_number <= 1 THEN 'original' ELSE 'revised' END
                                ELSE b.revision_status
                            END AS revision_status,
                            CASE WHEN pr.observation_id IS NOT NULL THEN FALSE ELSE b.is_latest_revision END AS is_latest_revision,
                            b.validation_status,
                            b.quarantine_reason,
                            CASE WHEN pr.observation_id IS NOT NULL AND pr.previous_checksum_sha256 IS NOT NULL THEN pr.previous_checksum_sha256 ELSE b.checksum_sha256 END AS checksum_sha256,
                            b.metadata_json
                        FROM base b
                        LEFT JOIN pit_rev pr ON b.observation_id = pr.observation_id AND pr.rn = 1
                        WHERE (b.publication_date IS NOT NULL AND b.publication_date <= ?)
                           OR (b.publication_date IS NULL AND b.observation_date <= ?)
                           OR pr.observation_id IS NOT NULL
                    )
                    """
                    pit_params = [*params, as_of_date, as_of_date, as_of_date, as_of_date]
                    cur = conn.execute(
                        f"""
                        {cte_sql}
                        SELECT *
                        FROM resolved
                        ORDER BY observation_date {order_dir}, series_id ASC, operator_id ASC NULLS FIRST
                        LIMIT ? OFFSET ?
                        """,
                        [*pit_params, fetch_limit, offset],
                    )
                    cols = [c[0] for c in cur.description]
                    fetched_rows = cur.fetchall()
                    has_more = len(fetched_rows) > limit
                    rows = fetched_rows[:limit]
                    total = (
                        int(conn.execute(f"{cte_sql} SELECT COUNT(*) FROM resolved", pit_params).fetchone()[0])
                        if (has_more or offset > 0)
                        else len(rows)
                    )
                else:
                    fallback_where = f"{where_sql} AND COALESCE(publication_date, observation_date) <= ?"
                    fallback_params = [*params, as_of_date]
                    cur = conn.execute(
                        f"""
                        SELECT *
                        FROM regulatory_observations
                        WHERE {fallback_where}
                        ORDER BY observation_date {order_dir}, series_id ASC, operator_id ASC NULLS FIRST
                        LIMIT ? OFFSET ?
                        """,
                        [*fallback_params, fetch_limit, offset],
                    )
                    cols = [c[0] for c in cur.description]
                    fetched_rows = cur.fetchall()
                    has_more = len(fetched_rows) > limit
                    rows = fetched_rows[:limit]
                    total = (
                        int(
                            conn.execute(
                                f"SELECT COUNT(*) FROM regulatory_observations WHERE {fallback_where}",
                                fallback_params,
                            ).fetchone()[0]
                        )
                        if (has_more or offset > 0)
                        else len(rows)
                    )
            else:
                cur = conn.execute(
                    f"""
                    SELECT *
                    FROM regulatory_observations
                    WHERE {where_sql}
                    ORDER BY observation_date {order_dir}, series_id ASC, operator_id ASC NULLS FIRST
                    LIMIT ? OFFSET ?
                    """,
                    [*params, fetch_limit, offset],
                )
                cols = [c[0] for c in cur.description]
                fetched_rows = cur.fetchall()
                has_more = len(fetched_rows) > limit
                rows = fetched_rows[:limit]
                total = (
                    int(conn.execute(f"SELECT COUNT(*) FROM regulatory_observations WHERE {where_sql}", params).fetchone()[0])
                    if (has_more or offset > 0)
                    else len(rows)
                )
            items = []
            for row in rows:
                rec = dict(zip(cols, row, strict=True))
                rec["metadata"] = json.loads(rec.pop("metadata_json") or "{}")
                if isinstance(rec.get("observation_date"), date):
                    rec["observation_date"] = rec["observation_date"].isoformat()
                if isinstance(rec.get("publication_date"), date):
                    rec["publication_date"] = rec["publication_date"].isoformat()
                if isinstance(rec.get("acquired_at_utc"), datetime):
                    rec["acquired_at_utc"] = rec["acquired_at_utc"].isoformat()
                items.append(rec)
            return items, total

    def query_policy_events(
        self,
        *,
        event_type: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        as_of_date: date | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not self.exists():
            return []
        clauses = ["1 = 1"]
        params: list[Any] = []
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if start_date:
            clauses.append("effective_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("effective_date <= ?")
            params.append(end_date)
        if as_of_date:
            clauses.append("announcement_date <= ?")
            params.append(as_of_date)
        where_sql = " AND ".join(clauses)
        with self._connect(write=False) as conn:
            cur = conn.execute(
                f"SELECT * FROM monetary_policy_events WHERE {where_sql} ORDER BY announcement_date DESC, effective_date DESC LIMIT ?",
                [*params, limit],
            )
            cols = [c[0] for c in cur.description]
            out = []
            for row in cur.fetchall():
                d = dict(zip(cols, row, strict=True))
                d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
                for k in ("announcement_date", "effective_date", "acquired_at_utc"):
                    if hasattr(d.get(k), "isoformat"):
                        d[k] = d[k].isoformat()
                out.append(d)
            return out

    def query_documents(
        self,
        *,
        category: str | None = None,
        provider: str | None = None,
        lifecycle_status: str | None = None,
        limit: int = 200,
    ) -> list[RegulatoryDocumentRecord]:
        if not self.exists():
            return []
        clauses = ["1 = 1"]
        params: list[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        if lifecycle_status:
            clauses.append("lifecycle_status = ?")
            params.append(lifecycle_status)
        where_sql = " AND ".join(clauses)
        with self._connect(write=False) as conn:
            cur = conn.execute(
                f"SELECT * FROM regulatory_documents WHERE {where_sql} ORDER BY publication_date DESC NULLS LAST, document_id ASC LIMIT ?",
                [*params, limit],
            )
            cols = [c[0] for c in cur.description]
            return [RegulatoryDocumentRecord.model_validate(dict(zip(cols, r, strict=True))) for r in cur.fetchall()]

    def query_revisions(self, *, series_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not self.exists():
            return []
        clauses = ["1 = 1"]
        params: list[Any] = []
        if series_id:
            clauses.append("series_id = ?")
            params.append(series_id)
        where_sql = " AND ".join(clauses)
        with self._connect(write=False) as conn:
            cur = conn.execute(
                f"SELECT * FROM regulatory_observation_revisions WHERE {where_sql} ORDER BY recorded_at_utc DESC LIMIT ?",
                [*params, limit],
            )
            cols = [c[0] for c in cur.description]
            out = []
            for row in cur.fetchall():
                d = dict(zip(cols, row, strict=True))
                for k in ("observation_date", "recorded_at_utc"):
                    if hasattr(d.get(k), "isoformat"):
                        d[k] = d[k].isoformat()
                out.append(d)
            return out

    def query_quality_events(self, *, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if not self.exists():
            return []
        clauses = ["1 = 1"]
        params: list[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        with self._connect(write=False) as conn:
            cur = conn.execute(
                f"SELECT * FROM regulatory_quality_events WHERE {' AND '.join(clauses)} ORDER BY created_at_utc DESC LIMIT ?",
                [*params, limit],
            )
            cols = [c[0] for c in cur.description]
            out = []
            for r in cur.fetchall():
                d = dict(zip(cols, r, strict=True))
                d["details"] = json.loads(d.pop("details_json") or "{}")
                if hasattr(d.get("created_at_utc"), "isoformat"):
                    d["created_at_utc"] = d["created_at_utc"].isoformat()
                out.append(d)
            return out

    def coverage_summary(self) -> dict[str, Any]:
        if not self.exists():
            return {
                "storage_ready": False,
                "db_path": str(self.db_path),
                "counts": {
                    "series_registered": len(self.registry.list_series()),
                    "observations_total": 0,
                    "observations_valid": 0,
                    "observations_quarantined": 0,
                    "policy_events": 0,
                    "documents": 0,
                    "revisions": 0,
                },
                "by_category": [],
                "by_provider": [],
                "recent_runs": [],
            }
        with self._connect(write=False) as conn:
            counts_row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM regulatory_series),
                    (SELECT COUNT(*) FROM regulatory_observations),
                    (SELECT COUNT(*) FROM regulatory_observations WHERE validation_status IN ('valid', 'needs_review')),
                    (SELECT COUNT(*) FROM regulatory_observations WHERE validation_status = 'quarantined'),
                    (SELECT COUNT(*) FROM monetary_policy_events),
                    (SELECT COUNT(*) FROM regulatory_documents),
                    (SELECT COUNT(*) FROM regulatory_observation_revisions)
                """
            ).fetchone()
            cat_rows = conn.execute(
                """
                SELECT
                    category,
                    COUNT(*) AS obs_count,
                    COUNT(DISTINCT series_id) AS series_count,
                    SUM(CASE WHEN validation_status IN ('valid', 'needs_review') THEN 1 ELSE 0 END) AS valid_count,
                    SUM(CASE WHEN validation_status = 'quarantined' THEN 1 ELSE 0 END) AS quarantined_count,
                    MIN(observation_date) AS earliest_date,
                    MAX(observation_date) AS latest_date,
                    MAX(publication_date) AS latest_publication_date
                FROM regulatory_observations
                GROUP BY category
                ORDER BY category
                """
            ).fetchall()
            prov_rows = conn.execute(
                """
                WITH obs_agg AS (
                    SELECT
                        source_provider AS provider_id,
                        COUNT(*) AS observations,
                        MAX(observation_date) AS latest_observation_date
                    FROM regulatory_observations
                    GROUP BY source_provider
                )
                SELECT
                    c.provider_id,
                    c.category,
                    c.cursor_date,
                    c.last_success_utc,
                    c.last_error,
                    COALESCE(o.observations, c.records_total) AS records_count,
                    o.latest_observation_date
                FROM regulatory_acquisition_cursors c
                LEFT JOIN obs_agg o ON o.provider_id = c.provider_id
                ORDER BY c.provider_id, c.category
                """
            ).fetchall()
            run_rows = conn.execute(
                """
                SELECT run_id, operation, provider_id, category, status, observations_upserted, revisions_recorded, events_upserted, documents_registered, finished_at_utc, error_message
                FROM regulatory_acquisition_runs
                ORDER BY finished_at_utc DESC
                LIMIT 20
                """
            ).fetchall()

        return {
            "storage_ready": True,
            "db_path": str(self.db_path),
            "counts": {
                "series_registered": int(counts_row[0]),
                "observations_total": int(counts_row[1]),
                "observations_valid": int(counts_row[2]),
                "observations_quarantined": int(counts_row[3]),
                "policy_events": int(counts_row[4]),
                "documents": int(counts_row[5]),
                "revisions": int(counts_row[6]),
            },
            "by_category": [
                {
                    "category": r[0],
                    "observations": int(r[1]),
                    "series_count": int(r[2]),
                    "valid_count": int(r[3]),
                    "quarantined_count": int(r[4]),
                    "earliest_date": r[5].isoformat() if r[5] else None,
                    "latest_date": r[6].isoformat() if r[6] else None,
                    "latest_publication_date": r[7].isoformat() if r[7] else None,
                }
                for r in cat_rows
            ],
            "by_provider": [
                {
                    "provider_id": r[0],
                    "category": r[1],
                    "cursor_date": r[2].isoformat() if r[2] else None,
                    "last_success_utc": r[3].isoformat() if r[3] else None,
                    "last_error": r[4],
                    "records_count": int(r[5]),
                    "latest_observation_date": r[6].isoformat() if r[6] else None,
                }
                for r in prov_rows
            ],
            "recent_runs": [
                {
                    "run_id": r[0],
                    "operation": r[1],
                    "provider_id": r[2],
                    "category": r[3],
                    "status": r[4],
                    "observations_upserted": int(r[5]),
                    "revisions_recorded": int(r[6]),
                    "events_upserted": int(r[7]),
                    "documents_registered": int(r[8]),
                    "finished_at_utc": r[9].isoformat() if r[9] else None,
                    "error_message": r[10],
                }
                for r in run_rows
            ],
        }
