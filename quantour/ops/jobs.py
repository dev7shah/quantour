"""Durable SQLite WAL job queue, strict state machine, schedule watermarks, and provider health ledger."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid
from typing import Any, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantour.ops.http_policy import FailureCategory
from quantour.ops.paths import default_ops_db_path

JobType = Literal[
    "market_quote_refresh",
    "market_candle_sync",
    "market_historical_backfill",
    "market_stream",
    "corporate_announcement_discovery",
    "corporate_action_discovery",
    "earnings_release_discovery",
    "investor_relations_sync",
    "financial_document_download",
    "financial_document_extraction",
    "financial_observation_validation",
    "financial_reconciliation",
    "financial_promotion",
    "fundamentals_filing_sync",
    "fx_reference_sync",
    "monetary_policy_sync",
    "banking_liquidity_sync",
    "government_yield_sync",
    "banking_system_sync",
    "sectoral_credit_sync",
    "monetary_aggregate_sync",
    "macro_context_sync",
    "trai_monthly_sync",
    "trai_quarterly_sync",
    "document_chunking",
    "rag_index_refresh",
    "analytical_refresh",
    "dataset_bundle_generation",
    "cache_maintenance",
]

JobState = Literal[
    "pending",
    "scheduled",
    "queued",
    "running",
    "waiting_for_dependency",
    "waiting_for_source_publication",
    "rate_limited",
    "retrying",
    "partially_successful",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
    "requires_review",
]

ACTIVE_JOB_STATES: frozenset[str] = frozenset(
    {
        "pending",
        "scheduled",
        "queued",
        "running",
        "waiting_for_dependency",
        "waiting_for_source_publication",
        "rate_limited",
        "retrying",
    }
)

TERMINAL_JOB_STATES: frozenset[str] = frozenset(
    {
        "completed",
        "partially_successful",
        "failed",
        "cancelled",
        "requires_review",
    }
)

VALID_STATE_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"scheduled", "queued", "waiting_for_dependency", "waiting_for_source_publication", "cancelled", "running"}),
    "scheduled": frozenset({"queued", "waiting_for_dependency", "waiting_for_source_publication", "running", "cancelled"}),
    "queued": frozenset({"running", "waiting_for_dependency", "waiting_for_source_publication", "rate_limited", "cancelled", "failed"}),
    "waiting_for_dependency": frozenset({"queued", "scheduled", "running", "failed", "cancelled"}),
    "waiting_for_source_publication": frozenset({"scheduled", "queued", "running", "completed", "cancelled"}),
    "running": frozenset(
        {
            "completed",
            "partially_successful",
            "failed",
            "retrying",
            "rate_limited",
            "waiting_for_source_publication",
            "requires_review",
            "interrupted",
            "cancelled",
        }
    ),
    "rate_limited": frozenset({"retrying", "queued", "scheduled", "failed", "cancelled"}),
    "retrying": frozenset({"queued", "running", "failed", "cancelled", "rate_limited", "waiting_for_source_publication"}),
    "interrupted": frozenset({"queued", "retrying", "failed", "cancelled"}),
    "partially_successful": frozenset({"queued", "retrying", "completed", "requires_review", "failed"}),
    "requires_review": frozenset({"completed", "queued", "retrying", "failed", "cancelled"}),
    "failed": frozenset({"queued", "retrying", "cancelled"}),
    "cancelled": frozenset({"queued"}),
    "completed": frozenset(),
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class LeaseOwnershipError(RuntimeError):
    """Raised when a worker no longer owns an active valid execution lease for a job."""


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class OpsJobRecord(BaseModel):
    """Durable Part 4 acquisition / processing job metadata."""

    model_config = ConfigDict(extra="ignore")

    job_id: str
    job_type: JobType
    provider_id: str
    targets: list[str] = Field(default_factory=list)
    priority: int = 20
    requested_start: str | None = None
    requested_end: str | None = None
    scheduled_at_utc: str
    started_at_utc: str | None = None
    ended_at_utc: str | None = None
    state: JobState = "pending"
    attempt_count: int = 0
    max_attempts: int = 3
    retry_base_seconds: float = 5.0
    dependency_job_ids: list[str] = Field(default_factory=list)
    cursor_json: dict[str, Any] = Field(default_factory=dict)
    progress_pct: float = 0.0
    output_artifacts: list[str] = Field(default_factory=list)
    outputs_persisted: bool = False
    validation_verified: bool = False
    record_counts: dict[str, int] = Field(default_factory=dict)
    error_category: FailureCategory | None = None
    error_message: str | None = None
    duration_seconds: float | None = None
    last_heartbeat_utc: str | None = None
    lease_owner: str | None = None
    lease_expires_at_utc: str | None = None
    cancellation_requested: bool = False
    idempotency_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at_utc: str
    updated_at_utc: str


class OpsStore:
    """Thread-safe SQLite WAL repository for Quantour jobs, schedules, health, and versions."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = (db_path or default_ops_db_path()).expanduser().resolve()
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ops_jobs (
                    job_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    targets_json TEXT NOT NULL DEFAULT '[]',
                    priority INTEGER NOT NULL DEFAULT 20,
                    requested_start TEXT,
                    requested_end TEXT,
                    scheduled_at_utc TEXT NOT NULL,
                    started_at_utc TEXT,
                    ended_at_utc TEXT,
                    state TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    retry_base_seconds REAL NOT NULL DEFAULT 5.0,
                    dependency_job_ids_json TEXT NOT NULL DEFAULT '[]',
                    cursor_json TEXT NOT NULL DEFAULT '{}',
                    progress_pct REAL NOT NULL DEFAULT 0.0,
                    output_artifacts_json TEXT NOT NULL DEFAULT '[]',
                    outputs_persisted INTEGER NOT NULL DEFAULT 0,
                    validation_verified INTEGER NOT NULL DEFAULT 0,
                    record_counts_json TEXT NOT NULL DEFAULT '{}',
                    error_category TEXT,
                    error_message TEXT,
                    duration_seconds REAL,
                    last_heartbeat_utc TEXT,
                    lease_owner TEXT,
                    lease_expires_at_utc TEXT,
                    cancellation_requested INTEGER NOT NULL DEFAULT 0,
                    idempotency_key TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ops_jobs_state_sched
                    ON ops_jobs(state, priority, scheduled_at_utc);
                CREATE INDEX IF NOT EXISTS idx_ops_jobs_idemp
                    ON ops_jobs(idempotency_key);

                CREATE TABLE IF NOT EXISTS ops_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    interval_seconds INTEGER NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_scheduled_utc TEXT,
                    last_run_utc TEXT,
                    next_run_utc TEXT,
                    last_job_id TEXT,
                    last_status TEXT,
                    misfire_count INTEGER NOT NULL DEFAULT 0,
                    updated_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ops_provider_health (
                    provider_id TEXT PRIMARY KEY,
                    operational_status TEXT NOT NULL DEFAULT 'unknown',
                    last_attempt_utc TEXT,
                    last_success_utc TEXT,
                    last_failed_utc TEXT,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_latency_ms REAL,
                    last_http_status INTEGER,
                    error_category TEXT,
                    last_error TEXT,
                    cooldown_until_utc TEXT,
                    records_total INTEGER NOT NULL DEFAULT 0,
                    updated_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ops_dataset_manifests (
                    manifest_id TEXT PRIMARY KEY,
                    generated_at_utc TEXT NOT NULL,
                    aggregate_version TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'verified',
                    manifest_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ops_audit_log (
                    audit_id TEXT PRIMARY KEY,
                    recorded_at_utc TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    from_state TEXT,
                    to_state TEXT,
                    details_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> OpsJobRecord:
        return OpsJobRecord(
            job_id=row["job_id"],
            job_type=row["job_type"],
            provider_id=row["provider_id"],
            targets=json.loads(row["targets_json"] or "[]"),
            priority=int(row["priority"]),
            requested_start=row["requested_start"],
            requested_end=row["requested_end"],
            scheduled_at_utc=row["scheduled_at_utc"],
            started_at_utc=row["started_at_utc"],
            ended_at_utc=row["ended_at_utc"],
            state=row["state"],
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
            retry_base_seconds=float(row["retry_base_seconds"]),
            dependency_job_ids=json.loads(row["dependency_job_ids_json"] or "[]"),
            cursor_json=json.loads(row["cursor_json"] or "{}"),
            progress_pct=float(row["progress_pct"]),
            output_artifacts=json.loads(row["output_artifacts_json"] or "[]"),
            outputs_persisted=bool(row["outputs_persisted"]),
            validation_verified=bool(row["validation_verified"]),
            record_counts=json.loads(row["record_counts_json"] or "{}"),
            error_category=row["error_category"],
            error_message=row["error_message"],
            duration_seconds=row["duration_seconds"],
            last_heartbeat_utc=row["last_heartbeat_utc"],
            lease_owner=row["lease_owner"],
            lease_expires_at_utc=row["lease_expires_at_utc"],
            cancellation_requested=bool(row["cancellation_requested"]),
            idempotency_key=row["idempotency_key"],
            payload=json.loads(row["payload_json"] or "{}"),
            created_at_utc=row["created_at_utc"],
            updated_at_utc=row["updated_at_utc"],
        )

    def submit_job(
        self,
        *,
        job_type: JobType,
        provider_id: str,
        targets: list[str] | None = None,
        priority: int = 20,
        requested_start: str | None = None,
        requested_end: str | None = None,
        scheduled_at_utc: str | None = None,
        max_attempts: int = 3,
        retry_base_seconds: float = 5.0,
        dependency_job_ids: list[str] | None = None,
        cursor: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> OpsJobRecord:
        """Create or return an active idempotent job in persistent storage."""
        now = utc_now_iso()
        deps = list(dependency_job_ids or [])
        with self.connect() as conn:
            if idempotency_key:
                existing = conn.execute(
                    f"""
                    SELECT * FROM ops_jobs
                    WHERE idempotency_key = ?
                      AND state IN ({','.join('?' for _ in ACTIVE_JOB_STATES)})
                    ORDER BY created_at_utc DESC LIMIT 1
                    """,
                    [idempotency_key, *sorted(ACTIVE_JOB_STATES)],
                ).fetchone()
                if existing is not None:
                    return self._row_to_job(existing)

            initial_state: JobState = "waiting_for_dependency" if deps else "queued"
            job_id = f"job_{job_type}_{uuid.uuid4().hex[:10]}"
            sched = scheduled_at_utc or now
            conn.execute(
                """
                INSERT INTO ops_jobs (
                    job_id, job_type, provider_id, targets_json, priority,
                    requested_start, requested_end, scheduled_at_utc,
                    state, max_attempts, retry_base_seconds, dependency_job_ids_json,
                    cursor_json, payload_json, idempotency_key, created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    job_id,
                    job_type,
                    provider_id,
                    json.dumps(list(targets or [])),
                    int(priority),
                    requested_start,
                    requested_end,
                    sched,
                    initial_state,
                    max(1, int(max_attempts)),
                    max(1.0, float(retry_base_seconds)),
                    json.dumps(deps),
                    json.dumps(cursor or {}),
                    json.dumps(payload or {}, default=str),
                    idempotency_key,
                    now,
                    now,
                ],
            )
            self._log_audit(conn, actor="ops", action="job_submitted", target_id=job_id, to_state=initial_state)
            row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            assert row is not None
            return self._row_to_job(row)

    def _log_audit(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        action: str,
        target_id: str,
        from_state: str | None = None,
        to_state: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO ops_audit_log (audit_id, recorded_at_utc, actor, action, target_id, from_state, to_state, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                f"aud_{uuid.uuid4().hex[:12]}",
                utc_now_iso(),
                actor,
                action,
                target_id,
                from_state,
                to_state,
                json.dumps(details or {}, default=str),
            ],
        )

    def get_job(self, job_id: str) -> OpsJobRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            return self._row_to_job(row) if row is not None else None

    def list_jobs(
        self,
        *,
        state: str | None = None,
        provider_id: str | None = None,
        job_type: str | None = None,
        limit: int | None = 100,
    ) -> list[OpsJobRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if state:
            clauses.append("state = ?")
            params.append(state)
        if provider_id:
            clauses.append("provider_id = ?")
            params.append(provider_id)
        if job_type:
            clauses.append("job_type = ?")
            params.append(job_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_clause = ""
        if limit is not None:
            limit_clause = "LIMIT ?"
            params.append(max(1, min(500, int(limit))))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM ops_jobs {where} ORDER BY created_at_utc DESC {limit_clause}",
                params,
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def transition_state(
        self,
        job_id: str,
        new_state: JobState,
        *,
        actor: str = "scheduler",
        expected_lease_owner: str | None = None,
        expected_state: JobState | None = None,
        outputs_persisted: bool | None = None,
        validation_verified: bool | None = None,
        record_counts: dict[str, int] | None = None,
        output_artifacts: list[str] | None = None,
        cursor: dict[str, Any] | None = None,
        progress_pct: float | None = None,
        error_category: FailureCategory | None = None,
        error_message: str | None = None,
        scheduled_at_utc: str | None = None,
    ) -> OpsJobRecord:
        """Apply a validated state transition, enforcing lease ownership, cancellation, and persistence."""
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            if row is None:
                raise ValueError(f"Unknown job_id '{job_id}'")
            cur = self._row_to_job(row)
            if expected_state is not None and cur.state != expected_state:
                return cur
            if expected_lease_owner is not None:
                if cur.state != "running" or cur.lease_owner != expected_lease_owner:
                    raise LeaseOwnershipError(
                        f"Lease ownership lost for job '{job_id}' "
                        f"(expected owner='{expected_lease_owner}', current='{cur.lease_owner}', state='{cur.state}')."
                    )
                lease_exp_dt = _parse_iso(cur.lease_expires_at_utc)
                if lease_exp_dt is not None and lease_exp_dt < now_dt and not cur.cancellation_requested:
                    raise LeaseOwnershipError(
                        f"Lease expired for job '{job_id}' at {cur.lease_expires_at_utc} before transition to '{new_state}'."
                    )

            if cur.cancellation_requested and new_state not in {"cancelled", "interrupted"}:
                new_state = "cancelled"
                if validation_verified is not None:
                    validation_verified = False
                error_message = error_message or "Job cancelled during execution."

            if new_state != cur.state and new_state not in VALID_STATE_TRANSITIONS.get(cur.state, frozenset()):
                raise ValueError(f"Invalid job state transition: {cur.state} -> {new_state}")

            eff_persisted = cur.outputs_persisted if outputs_persisted is None else bool(outputs_persisted)
            eff_validated = cur.validation_verified if validation_verified is None else bool(validation_verified)
            if new_state == "completed" and not (eff_persisted and eff_validated):
                raise ValueError(
                    f"Job '{job_id}' cannot enter 'completed' before outputs are persisted and validated."
                )

            started = cur.started_at_utc
            ended = cur.ended_at_utc
            dur = cur.duration_seconds
            if new_state in TERMINAL_JOB_STATES:
                ended = now
                s_dt = _parse_iso(started)
                e_dt = _parse_iso(ended)
                if s_dt and e_dt:
                    dur = round(max(0.0, (e_dt - s_dt).total_seconds()), 3)

            conn.execute(
                """
                UPDATE ops_jobs
                SET state = ?,
                    outputs_persisted = ?,
                    validation_verified = ?,
                    record_counts_json = ?,
                    output_artifacts_json = ?,
                    cursor_json = ?,
                    progress_pct = ?,
                    error_category = ?,
                    error_message = ?,
                    scheduled_at_utc = COALESCE(?, scheduled_at_utc),
                    ended_at_utc = ?,
                    duration_seconds = ?,
                    lease_owner = CASE WHEN ? IN ('running', 'queued', 'retrying') THEN lease_owner ELSE NULL END,
                    lease_expires_at_utc = CASE WHEN ? IN ('running') THEN lease_expires_at_utc ELSE NULL END,
                    updated_at_utc = ?
                WHERE job_id = ?
                """,
                [
                    new_state,
                    int(eff_persisted),
                    int(eff_validated),
                    json.dumps(record_counts if record_counts is not None else cur.record_counts),
                    json.dumps(output_artifacts if output_artifacts is not None else cur.output_artifacts),
                    json.dumps(cursor if cursor is not None else cur.cursor_json),
                    float(100.0 if new_state == "completed" else (progress_pct if progress_pct is not None else cur.progress_pct)),
                    error_category if error_category is not None else (None if new_state == "completed" else cur.error_category),
                    error_message if error_message is not None else (None if new_state == "completed" else cur.error_message),
                    scheduled_at_utc,
                    ended,
                    dur,
                    new_state,
                    new_state,
                    now,
                    job_id,
                ],
            )
            self._log_audit(conn, actor=actor, action="state_transition", target_id=job_id, from_state=cur.state, to_state=new_state)
            updated = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            assert updated is not None
            return self._row_to_job(updated)

    def acquire_next_runnable_job(
        self,
        *,
        lease_owner: str,
        lease_seconds: int = 120,
        per_provider_limit: int = 1,
        allowed_job_types: set[str] | None = None,
        allowed_providers: set[str] | None = None,
        allowed_job_ids: set[str] | None = None,
    ) -> OpsJobRecord | None:
        """Promote satisfied dependency jobs and atomically lease the highest-priority runnable job."""
        if (
            (allowed_job_types is not None and not allowed_job_types)
            or (allowed_providers is not None and not allowed_providers)
            or (allowed_job_ids is not None and not allowed_job_ids)
        ):
            return None
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        lease_exp = (now_dt + timedelta(seconds=max(15, int(lease_seconds)))).isoformat()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 1. Check waiting_for_dependency jobs
            waiting = conn.execute("SELECT * FROM ops_jobs WHERE state = 'waiting_for_dependency'").fetchall()
            _active_dep_states = {
                "pending",
                "scheduled",
                "queued",
                "running",
                "waiting_for_dependency",
                "retrying",
                "rate_limited",
                "waiting_for_source_publication",
            }
            for wrow in waiting:
                deps = json.loads(wrow["dependency_job_ids_json"] or "[]")
                if not deps:
                    conn.execute("UPDATE ops_jobs SET state = 'queued', updated_at_utc = ? WHERE job_id = ?", [now, wrow["job_id"]])
                    continue
                dep_rows = conn.execute(
                    f"SELECT job_id, state FROM ops_jobs WHERE job_id IN ({','.join('?' for _ in deps)})",
                    deps,
                ).fetchall()
                states = {d["job_id"]: d["state"] for d in dep_rows}
                payload_meta = json.loads(wrow["payload_json"] or "{}")
                allow_partial = bool(payload_meta.get("allow_partial_deps"))
                if allow_partial:
                    if any(states.get(did) in _active_dep_states for did in deps):
                        continue
                    has_ok = any(states.get(did) in {"completed", "partially_successful", "requires_review"} for did in deps)
                    if has_ok or wrow["job_type"] == "analytical_refresh":
                        conn.execute(
                            "UPDATE ops_jobs SET state = 'queued', updated_at_utc = ? WHERE job_id = ?",
                            [now, wrow["job_id"]],
                        )
                    else:
                        conn.execute(
                            "UPDATE ops_jobs SET state = 'failed', error_category = 'internal_error', error_message = 'All upstream dependencies failed or cancelled.', ended_at_utc = ?, updated_at_utc = ? WHERE job_id = ?",
                            [now, now, wrow["job_id"]],
                        )
                elif any(states.get(did) in {"failed", "cancelled"} for did in deps):
                    conn.execute(
                        "UPDATE ops_jobs SET state = 'failed', error_category = 'internal_error', error_message = 'Upstream dependency failed or cancelled.', ended_at_utc = ?, updated_at_utc = ? WHERE job_id = ?",
                        [now, now, wrow["job_id"]],
                    )
                elif all(states.get(did) in {"completed", "partially_successful"} for did in deps):
                    conn.execute(
                        "UPDATE ops_jobs SET state = 'queued', updated_at_utc = ? WHERE job_id = ?",
                        [now, wrow["job_id"]],
                    )

            # 2. Check active per-provider concurrency & cooldowns and push ALL filters into SQL BEFORE LIMIT
            running_counts = {
                r["provider_id"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT provider_id, COUNT(*) AS cnt FROM ops_jobs WHERE state = 'running' GROUP BY provider_id"
                ).fetchall()
            }
            cooldowns = {
                r["provider_id"]: r["cooldown_until_utc"]
                for r in conn.execute("SELECT provider_id, cooldown_until_utc FROM ops_provider_health WHERE cooldown_until_utc IS NOT NULL").fetchall()
            }
            excluded_providers = {
                pid for pid, cnt in running_counts.items() if cnt >= max(1, int(per_provider_limit))
            } | {
                pid
                for pid, cd in cooldowns.items()
                if (cd_dt := _parse_iso(cd)) is not None and cd_dt > now_dt
            }

            where_clauses = [
                "state IN ('queued', 'scheduled', 'retrying', 'rate_limited', 'waiting_for_source_publication')",
                "scheduled_at_utc <= ?",
                "cancellation_requested = 0",
            ]
            sql_params: list[Any] = [now]
            if allowed_job_types is not None:
                sorted_jt = sorted(allowed_job_types)
                where_clauses.append(f"job_type IN ({','.join('?' for _ in sorted_jt)})")
                sql_params.extend(sorted_jt)
            if allowed_providers is not None:
                eff_provs = sorted(allowed_providers - excluded_providers)
                if not eff_provs:
                    return None
                where_clauses.append(f"provider_id IN ({','.join('?' for _ in eff_provs)})")
                sql_params.extend(eff_provs)
            elif excluded_providers:
                sorted_excl = sorted(excluded_providers)
                where_clauses.append(f"provider_id NOT IN ({','.join('?' for _ in sorted_excl)})")
                sql_params.extend(sorted_excl)
            if allowed_job_ids is not None:
                sorted_ids = sorted(allowed_job_ids)
                where_clauses.append(f"job_id IN ({','.join('?' for _ in sorted_ids)})")
                sql_params.extend(sorted_ids)

            cand = conn.execute(
                f"""
                SELECT * FROM ops_jobs
                WHERE {' AND '.join(where_clauses)}
                ORDER BY priority ASC, scheduled_at_utc ASC, created_at_utc ASC
                LIMIT 1
                """,
                sql_params,
            ).fetchone()

            if cand is not None:
                conn.execute(
                    """
                    UPDATE ops_jobs
                    SET state = 'running',
                        attempt_count = attempt_count + 1,
                        started_at_utc = COALESCE(started_at_utc, ?),
                        last_heartbeat_utc = ?,
                        lease_owner = ?,
                        lease_expires_at_utc = ?,
                        updated_at_utc = ?
                    WHERE job_id = ?
                    """,
                    [now, now, lease_owner, lease_exp, now, cand["job_id"]],
                )
                row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [cand["job_id"]]).fetchone()
                assert row is not None
                return self._row_to_job(row)
        return None

    def heartbeat_job(self, job_id: str, *, lease_owner: str, lease_seconds: int = 120, progress_pct: float | None = None) -> bool:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        lease_exp = (now_dt + timedelta(seconds=max(15, int(lease_seconds)))).isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE ops_jobs
                SET last_heartbeat_utc = ?,
                    lease_expires_at_utc = ?,
                    progress_pct = COALESCE(?, progress_pct),
                    updated_at_utc = ?
                WHERE job_id = ? AND state = 'running' AND lease_owner = ? AND cancellation_requested = 0
                """,
                [now, lease_exp, progress_pct, now, job_id, lease_owner],
            )
            return cur.rowcount == 1

    def check_lease_and_cancellation(self, job_id: str, *, lease_owner: str | None) -> str | None:
        """Return 'cancelled' or 'lease_lost' if an active worker must stop, else None."""
        j = self.get_job(job_id)
        if j is None:
            return "lease_lost"
        if j.cancellation_requested or j.state == "cancelled":
            return "cancelled"
        if lease_owner is not None and (j.state != "running" or j.lease_owner != lease_owner):
            return "lease_lost"
        return None

    def recover_stale_jobs(self, *, requeue: bool = True) -> list[OpsJobRecord]:
        """Mark expired-lease running jobs as interrupted (and optionally requeue retryable ones)."""
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        recovered: list[OpsJobRecord] = []
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM ops_jobs WHERE state = 'running'").fetchall()
            for row in rows:
                exp = _parse_iso(row["lease_expires_at_utc"])
                if exp is not None and exp < now_dt:
                    attempts = int(row["attempt_count"])
                    max_att = int(row["max_attempts"])
                    target_state: JobState = "queued" if (requeue and attempts < max_att) else "interrupted"
                    conn.execute(
                        """
                        UPDATE ops_jobs
                        SET state = ?,
                            error_category = 'internal_error',
                            error_message = 'Worker lease expired; recovered stale running job.',
                            lease_owner = NULL,
                            lease_expires_at_utc = NULL,
                            updated_at_utc = ?
                        WHERE job_id = ?
                        """,
                        [target_state, now, row["job_id"]],
                    )
                    self._log_audit(conn, actor="recovery", action="recover_stale_job", target_id=row["job_id"], from_state="running", to_state=target_state)
                    r2 = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [row["job_id"]]).fetchone()
                    if r2 is not None:
                        recovered.append(self._row_to_job(r2))
        return recovered

    def cancel_job(self, job_id: str, *, actor: str = "cli") -> OpsJobRecord:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            if row is None:
                raise ValueError(f"Unknown job_id '{job_id}'")
            cur = self._row_to_job(row)
            if cur.state in TERMINAL_JOB_STATES and cur.state != "requires_review":
                raise ValueError(f"Cannot cancel job in terminal state '{cur.state}'.")
            if cur.state == "running":
                conn.execute(
                    "UPDATE ops_jobs SET cancellation_requested = 1, updated_at_utc = ? WHERE job_id = ?",
                    [utc_now_iso(), job_id],
                )
                self._log_audit(conn, actor=actor, action="cancel_requested", target_id=job_id, from_state="running", to_state="running")
                r2 = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
                assert r2 is not None
                return self._row_to_job(r2)
        return self.transition_state(job_id, "cancelled", actor=actor, error_message="Cancelled by user.")

    def retry_job(self, job_id: str, *, actor: str = "cli") -> OpsJobRecord:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            if row is None:
                raise ValueError(f"Unknown job_id '{job_id}'")
            cur = self._row_to_job(row)
            if cur.state not in {"failed", "interrupted", "cancelled", "partially_successful", "requires_review"}:
                raise ValueError(f"Job '{job_id}' in state '{cur.state}' is not eligible for manual retry.")
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE ops_jobs
                SET state = 'queued',
                    scheduled_at_utc = ?,
                    max_attempts = CASE WHEN attempt_count >= max_attempts THEN attempt_count + 1 ELSE max_attempts END,
                    cancellation_requested = 0,
                    error_category = NULL,
                    error_message = NULL,
                    ended_at_utc = NULL,
                    updated_at_utc = ?
                WHERE job_id = ?
                """,
                [now, now, job_id],
            )
            self._log_audit(conn, actor=actor, action="manual_retry", target_id=job_id, from_state=cur.state, to_state="queued")
            r2 = conn.execute("SELECT * FROM ops_jobs WHERE job_id = ?", [job_id]).fetchone()
            assert r2 is not None
            return self._row_to_job(r2)

    def record_provider_outcome(
        self,
        *,
        provider_id: str,
        success: bool,
        latency_ms: float | None = None,
        http_status: int | None = None,
        error_category: FailureCategory | None = None,
        error_message: str | None = None,
        records_delta: int = 0,
        cooldown_seconds: int = 300,
    ) -> dict[str, Any]:
        """Update persistent rolling provider health & enter cooldown after repeated or permanent failures."""
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ops_provider_health WHERE provider_id = ?", [provider_id]).fetchone()
            prev_fails = int(row["consecutive_failures"]) if row is not None else 0
            prev_records = int(row["records_total"]) if row is not None else 0
            if success:
                status = "healthy"
                fails = 0
                cooldown_until = None
                last_ok = now
                last_fail = row["last_failed_utc"] if row is not None else None
                err_cat = None
                err_msg = None
            else:
                fails = prev_fails + 1
                last_ok = row["last_success_utc"] if row is not None else None
                last_fail = now
                err_cat = error_category or "internal_error"
                err_msg = error_message
                if err_cat in {"access_restricted", "auth_required"}:
                    status = "blocked" if err_cat == "access_restricted" else "unconfigured"
                    cooldown_until = (now_dt + timedelta(seconds=max(cooldown_seconds, 1800))).isoformat()
                elif err_cat == "rate_limited" or fails >= 2:
                    status = "degraded" if fails < 3 else "failed"
                    cooldown_until = (now_dt + timedelta(seconds=min(3600, cooldown_seconds * fails))).isoformat()
                else:
                    status = "degraded"
                    cooldown_until = row["cooldown_until_utc"] if row is not None else None

            conn.execute(
                """
                INSERT OR REPLACE INTO ops_provider_health (
                    provider_id, operational_status, last_attempt_utc, last_success_utc,
                    last_failed_utc, consecutive_failures, last_latency_ms, last_http_status,
                    error_category, last_error, cooldown_until_utc, records_total, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    provider_id,
                    status,
                    now,
                    last_ok,
                    last_fail,
                    fails,
                    latency_ms,
                    http_status,
                    err_cat,
                    err_msg,
                    cooldown_until,
                    max(0, prev_records + max(0, int(records_delta))),
                    now,
                ],
            )
            r2 = conn.execute("SELECT * FROM ops_provider_health WHERE provider_id = ?", [provider_id]).fetchone()
            assert r2 is not None
            return dict(r2)

    def list_provider_health(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM ops_provider_health ORDER BY provider_id").fetchall()
            return {r["provider_id"]: dict(r) for r in rows}

    def upsert_schedule(
        self,
        *,
        schedule_id: str,
        job_type: str,
        provider_id: str,
        interval_seconds: int,
        enabled: bool,
        next_run_utc: str,
        last_scheduled_utc: str | None = None,
        last_run_utc: str | None = None,
        last_job_id: str | None = None,
        last_status: str | None = None,
        misfire_increment: int = 0,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM ops_schedules WHERE schedule_id = ?", [schedule_id]).fetchone()
            prev_misfires = int(row["misfire_count"]) if row is not None else 0
            conn.execute(
                """
                INSERT OR REPLACE INTO ops_schedules (
                    schedule_id, job_type, provider_id, interval_seconds, enabled,
                    last_scheduled_utc, last_run_utc, next_run_utc, last_job_id,
                    last_status, misfire_count, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    schedule_id,
                    job_type,
                    provider_id,
                    int(interval_seconds),
                    int(enabled),
                    last_scheduled_utc or (row["last_scheduled_utc"] if row is not None else None),
                    last_run_utc or (row["last_run_utc"] if row is not None else None),
                    next_run_utc,
                    last_job_id or (row["last_job_id"] if row is not None else None),
                    last_status or (row["last_status"] if row is not None else None),
                    prev_misfires + max(0, int(misfire_increment)),
                    now,
                ],
            )

    def get_schedules(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM ops_schedules ORDER BY schedule_id").fetchall()
            return {r["schedule_id"]: dict(r) for r in rows}

    def record_schedule_run_outcome(
        self,
        schedule_id: str,
        *,
        last_status: str,
        last_run_utc: str | None = None,
        last_job_id: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE ops_schedules
                SET last_run_utc = COALESCE(?, last_run_utc),
                    last_job_id = COALESCE(?, last_job_id),
                    last_status = ?,
                    updated_at_utc = ?
                WHERE schedule_id = ?
                """,
                [last_run_utc or now, last_job_id, last_status, now, schedule_id],
            )

    def save_dataset_manifest(self, manifest: dict[str, Any]) -> str:
        manifest_id = str(manifest.get("manifest_id") or f"manifest_{uuid.uuid4().hex[:10]}")
        agg = str(manifest.get("aggregate_version") or hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:16])
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO ops_dataset_manifests (manifest_id, generated_at_utc, aggregate_version, status, manifest_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                [manifest_id, now, agg, str(manifest.get("status") or "verified"), json.dumps(manifest, ensure_ascii=False, default=str)],
            )
        return manifest_id

    def get_latest_dataset_manifest(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT manifest_json FROM ops_dataset_manifests ORDER BY generated_at_utc DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["manifest_json"]) if row is not None else None

    def summary_counts(self) -> dict[str, Any]:
        with self.connect() as conn:
            by_state = {
                r["state"]: int(r["cnt"])
                for r in conn.execute("SELECT state, COUNT(*) AS cnt FROM ops_jobs GROUP BY state").fetchall()
            }
            recent = [
                self._row_to_job(r).model_dump(mode="json")
                for r in conn.execute("SELECT * FROM ops_jobs ORDER BY created_at_utc DESC LIMIT 15").fetchall()
            ]
        return {
            "jobs_total": sum(by_state.values()),
            "running": by_state.get("running", 0),
            "pending_or_queued": sum(
                by_state.get(s, 0)
                for s in ("pending", "scheduled", "queued", "waiting_for_dependency", "waiting_for_source_publication", "retrying", "rate_limited")
            ),
            "failed": by_state.get("failed", 0) + by_state.get("interrupted", 0),
            "requires_review": by_state.get("requires_review", 0),
            "completed": by_state.get("completed", 0) + by_state.get("partially_successful", 0),
            "by_state": by_state,
            "recent_jobs": recent,
        }
