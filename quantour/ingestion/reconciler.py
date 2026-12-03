"""Cross-source reconciliation, restatement detection, and conflict quarantine."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from quantour.core.normalization import check_scope_comparability
from quantour.ingestion.registry import IngestionRegistry
from quantour.ingestion.staging import DEFAULT_LEDGER_PATH, IngestionLedger


@dataclass(frozen=True)
class ReconciliationResult:
    """Summary of cross-source reconciliation across staged candidates."""

    groups_evaluated: int
    single_source_verified: int
    reconciled_matches: int
    primary_precedence_wins: int
    duplicates_superseded: int
    restatements_detected: int
    quarantined_conflicts: int
    restricted_agreement_blocked: int
    incompatible_comparisons: tuple[dict[str, Any], ...]
    conflict_details: tuple[dict[str, Any], ...]


def warehouse_observation_rows(conn: duckdb.DuckDBPyConnection, company_id: str | None = None) -> list[dict[str, Any]]:
    tables = {row[0] for row in conn.execute("SHOW TABLES").fetchall()}
    if "observations" not in tables:
        return []
    has_context = "ingestion_observation_context" in tables
    context_join = (
        "LEFT JOIN ingestion_observation_context c ON c.observation_id = o.observation_id"
        if has_context else ""
    )
    context_columns = (
        "c.observation_id IS NOT NULL AS has_source_context, c.source_period_start, c.source_period_end, c.source_currency"
        if has_context else
        "FALSE AS has_source_context, NULL AS source_period_start, NULL AS source_period_end, NULL AS source_currency"
    )
    query = f"""
        SELECT o.observation_id, o.company_id, o.period_id, o.metric_id,
               o.reporting_scope, o.scope_group, o.canonical_value, o.canonical_unit,
               o.source_id, o.review_status, o.validation_status, o.evidence_snippet, o.ingested_at,
               s.source_type, s.publication_date, p.period_start_date, p.period_end_date, {context_columns}
        FROM observations o
        LEFT JOIN sources s ON o.source_id = s.source_id
        LEFT JOIN reporting_periods p ON o.period_id = p.period_id
        {context_join}
    """
    params = []
    if company_id:
        query += " WHERE o.company_id = ?"
        params.append(company_id.strip().lower())
    cursor = conn.execute(query, params)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def comparison_context(row: dict[str, Any]) -> tuple:
    return (row["scope_group"], row["canonical_unit"], row["source_currency"],
            row["source_period_start"], row["source_period_end"])


def compatible_baseline(row: dict[str, Any], baseline: dict[str, Any]) -> bool:
    if baseline["has_source_context"]:
        normalized = dict(baseline)
        for field in ("source_period_start", "source_period_end"):
            value = normalized[field]
            normalized[field] = str(value) if value is not None else None
        return comparison_context(row) == comparison_context(normalized)

    # Legacy observations are keyed to their stored calendar window. For instant
    # facts only its end date is relevant. Compare only what their schema recorded.
    currency = baseline["canonical_unit"].split("_", 1)[0]
    return (
        row["scope_group"] == baseline["scope_group"]
        and row["canonical_unit"] == baseline["canonical_unit"]
        and (row["source_currency"] is None or row["source_currency"] == currency)
        and row["source_period_end"] == str(baseline["period_end_date"])
        and (row["source_period_start"] is None or row["source_period_start"] == str(baseline["period_start_date"]))
    )


def _read_warehouse_baselines(
    target_db_path: Path | None,
    company_id: str | None = None,
) -> dict[tuple[str, str, str, str], dict[str, Any]]:
    if not target_db_path or not Path(target_db_path).exists():
        return {}
    conn = duckdb.connect(str(target_db_path), read_only=True)
    try:
        return {
            (row["company_id"], row["period_id"], row["metric_id"], row["reporting_scope"]): row
            for row in warehouse_observation_rows(conn, company_id)
            if row["validation_status"] == "valid" and row["review_status"] == "verified"
        }
    finally:
        conn.close()


def _tolerance_for_row(row: dict[str, Any], registry: IngestionRegistry) -> tuple[float, float]:
    mapping_id = row.get("mapping_id")
    if mapping_id:
        for rule in registry.mappings:
            if rule.mapping_id == mapping_id:
                return rule.tolerance_abs, rule.tolerance_rel
    return 0.01, 0.005


def _precedence_key(row: dict[str, Any], registry: IngestionRegistry) -> tuple[int, int, str, int]:
    """Deterministic precedence tuple: non-restricted > source_type precedence > publication_date > version."""
    non_restricted = 0 if row["restricted"] else 1
    prec = registry.source_precedence(row["source_type"])
    pub = str(row.get("publication_date") or "0000-00-00")
    ver = int(row.get("version_number") or 1)
    return non_restricted, prec, pub, ver


def _compute_diffs(val_a: float | None, val_b: float | None) -> tuple[float, float]:
    if val_a is None or val_b is None:
        return 0.0, 0.0
    abs_diff = abs(val_a - val_b)
    rel_diff = abs_diff / max(abs(val_b), 1e-9)
    return abs_diff, rel_diff


def reconcile_staged_observations(
    ledger: IngestionLedger | None = None,
    registry: IngestionRegistry | None = None,
    *,
    company_id: str | None = None,
    target_db_path: Path | None = None,
    resolve_by_precedence: bool = True,
    precedence_escalation_rel_cap: float = 0.10,
    allow_restricted_internal: bool = False,
    dry_run: bool = False,
) -> ReconciliationResult:
    """Reconcile staged valid candidates with each other and with verified warehouse baselines."""
    from quantour.ingestion.registry import load_ingestion_registry

    ledger = ledger or IngestionLedger(DEFAULT_LEDGER_PATH)
    reg = registry or load_ingestion_registry()
    all_rows = ledger.fetch_observations(company_id=company_id, include_blocked=False)
    candidates = [
        r
        for r in all_rows
        if r["validation_status"] == "valid" and r["promotion_status"] == "unpromoted"
    ]
    baselines = _read_warehouse_baselines(target_db_path, company_id=company_id)

    # Check scope / unit incompatibilities across staged facts for same company + period + metric.
    incompatibles: list[dict[str, Any]] = []
    by_cpm: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        if row["period_id"] and row["metric_id"]:
            by_cpm[(row["company_id"], row["period_id"], row["metric_id"])].append(row)

    for cpm_key, grp in by_cpm.items():
        scopes = sorted({(g["reporting_scope"], g["scope_group"], g["canonical_unit"]) for g in grp})
        if len(scopes) > 1:
            base_s = scopes[0]
            for other_s in scopes[1:]:
                scope_ok, _scope_groups = check_scope_comparability([base_s[1], other_s[1]])
                scope_msg = (
                    f"Incompatible scope_groups: {base_s[1]} vs {other_s[1]}"
                    if not scope_ok
                    else ""
                )
                unit_ok = base_s[2] == other_s[2]
                if not scope_ok or not unit_ok:
                    incompatibles.append(
                        {
                            "company_id": cpm_key[0],
                            "period_id": cpm_key[1],
                            "metric_id": cpm_key[2],
                            "left": {"scope": base_s[0], "scope_group": base_s[1], "unit": base_s[2]},
                            "right": {"scope": other_s[0], "scope_group": other_s[1], "unit": other_s[2]},
                            "reason": scope_msg if not scope_ok else f"Unit mismatch ({base_s[2]} vs {other_s[2]}).",
                        }
                    )

    # Compare only like-for-like facts in a warehouse slot.
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        if not row["period_id"] or not row["metric_id"]:
            continue
        groups[
            (
                row["company_id"],
                row["period_id"],
                row["metric_id"],
                row["reporting_scope"],
            )
        ].append(row)

    updates: list[dict[str, Any]] = []
    conflicts_out: list[dict[str, Any]] = []
    single_cnt = 0
    match_cnt = 0
    prec_win_cnt = 0
    dup_cnt = 0
    restate_cnt = 0
    quarantine_cnt = 0
    restricted_block_cnt = 0

    for gkey, grp in sorted(groups.items()):
        cid, pid, mid, rscope = gkey
        ranked = sorted(grp, key=lambda r: _precedence_key(r, reg), reverse=True)
        winner = ranked[0]
        tol_abs, tol_rel = _tolerance_for_row(winner, reg)

        # Policy rule: agreement or presence of restricted unofficial sources NEVER grants deployment authority.
        def _is_blocked_restricted(row_item: dict[str, Any]) -> bool:
            if row_item["provider"] in {"yahoo", "yfinance"}:
                return True
            if row_item["restricted"] and not allow_restricted_internal:
                return True
            return False

        if all(_is_blocked_restricted(r) for r in ranked):
            for r in ranked:
                restricted_block_cnt += 1
                updates.append(
                    {
                        "staged_id": r["staged_id"],
                        "reconciliation_status": "agreement_without_authority_blocked",
                        "reconciliation_notes": (
                            "Blocked: restricted/unofficial sources cannot self-verify even if multiple feeds agree."
                        ),
                        "reconciled_with": json.dumps({"peers": [p["source_id"] for p in ranked]}),
                        "approval_status": "not_eligible",
                        "validation_status": r["validation_status"],
                        "supersedes_observation_id": r["supersedes_observation_id"],
                    }
                )
            continue

        # Exclude restricted rows from non-restricted comparison after flagging them explicitly.
        auth_ranked = [r for r in ranked if not _is_blocked_restricted(r)]
        restricted_peers = [r for r in ranked if _is_blocked_restricted(r)]
        for rpeer in restricted_peers:
            restricted_block_cnt += 1
            updates.append(
                {
                    "staged_id": rpeer["staged_id"],
                    "reconciliation_status": "agreement_without_authority_blocked",
                    "reconciliation_notes": f"Restricted peer superseded and excluded ({rpeer['license_class']}).",
                    "reconciled_with": json.dumps({"primary": auth_ranked[0]["source_id"]}),
                    "approval_status": "not_eligible",
                    "validation_status": rpeer["validation_status"],
                    "supersedes_observation_id": None,
                }
            )

        primary = auth_ranked[0]
        baseline = baselines.get((cid, pid, mid, rscope))
        context_mismatch = any(comparison_context(row) != comparison_context(primary) for row in auth_ranked[1:])
        baseline_mismatch = baseline is not None and not compatible_baseline(primary, baseline)
        if context_mismatch or baseline_mismatch:
            reason = "Reporting dates, scope group, unit, or currency differ within the same warehouse slot."
            incompatibles.append({"company_id": cid, "period_id": pid, "metric_id": mid,
                                  "reporting_scope": rscope, "reason": reason})
            for row in auth_ranked:
                updates.append({"staged_id": row["staged_id"], "reconciliation_status": "quarantined_conflict",
                                "reconciliation_notes": reason, "reconciled_with": None,
                                "approval_status": "not_eligible", "validation_status": "quarantined",
                                "supersedes_observation_id": None})
            quarantine_cnt += len(auth_ranked)
            continue

        # Check staged peers against `primary`.
        has_conflict = False
        has_restatement = False
        has_prec_win = False
        has_match = False
        peer_summaries: list[dict[str, Any]] = []

        for peer in auth_ranked[1:]:
            abs_diff, rel_diff = _compute_diffs(primary["canonical_value"], peer["canonical_value"])
            same_val = (
                primary["canonical_value"] is not None
                and peer["canonical_value"] is not None
                and (abs_diff <= tol_abs or rel_diff <= tol_rel)
            )
            prec_p = reg.source_precedence(primary["source_type"])
            prec_q = reg.source_precedence(peer["source_type"])
            pub_p = str(primary.get("publication_date") or "")
            pub_q = str(peer.get("publication_date") or "")

            same_type_restatement = (
                prec_p == prec_q
                and bool(pub_p)
                and pub_p > pub_q
                and primary["source_type"] == peer["source_type"]
                and abs_diff > 1e-6
            )

            peer_info = {
                "source_id": peer["source_id"],
                "value": peer["canonical_value"],
                "abs_diff": round(abs_diff, 6),
                "rel_diff": round(rel_diff, 6),
            }
            peer_summaries.append(peer_info)

            if same_type_restatement:
                has_restatement = True
                dup_cnt += 1
                updates.append(
                    {
                        "staged_id": peer["staged_id"],
                        "reconciliation_status": "duplicate_superseded",
                        "reconciliation_notes": (
                            f"Restated by newer filing {primary['source_id']} ({peer['canonical_value']} -> {primary['canonical_value']})."
                        ),
                        "reconciled_with": json.dumps({"superseded_by": primary["source_id"], **peer_info}),
                        "approval_status": "not_eligible",
                        "validation_status": peer["validation_status"],
                        "supersedes_observation_id": None,
                    }
                )
            elif same_val:
                has_match = True
                dup_cnt += 1
                updates.append(
                    {
                        "staged_id": peer["staged_id"],
                        "reconciliation_status": "duplicate_superseded",
                        "reconciliation_notes": (
                            f"Matched {primary['source_id']} within tolerance (abs={abs_diff:.4f}, rel={rel_diff:.4%}); superseded duplicate."
                        ),
                        "reconciled_with": json.dumps({"primary": primary["source_id"], **peer_info}),
                        "approval_status": "not_eligible",
                        "validation_status": peer["validation_status"],
                        "supersedes_observation_id": None,
                    }
                )
            elif prec_p == prec_q and pub_p > pub_q:
                # Newer filing from same precedence tier changing an earlier number = restatement!
                has_restatement = True
                dup_cnt += 1
                updates.append(
                    {
                        "staged_id": peer["staged_id"],
                        "reconciliation_status": "duplicate_superseded",
                        "reconciliation_notes": (
                            f"Restated by newer filing {primary['source_id']} ({peer['canonical_value']} -> {primary['canonical_value']})."
                        ),
                        "reconciled_with": json.dumps({"superseded_by": primary["source_id"], **peer_info}),
                        "approval_status": "not_eligible",
                        "validation_status": peer["validation_status"],
                        "supersedes_observation_id": None,
                    }
                )
            elif prec_p > prec_q and resolve_by_precedence and rel_diff <= precedence_escalation_rel_cap:
                has_prec_win = True
                dup_cnt += 1
                updates.append(
                    {
                        "staged_id": peer["staged_id"],
                        "reconciliation_status": "duplicate_superseded",
                        "reconciliation_notes": (
                            f"Secondary source {peer['source_type']}={peer['canonical_value']} differed from primary "
                            f"{primary['source_type']}={primary['canonical_value']} (abs={abs_diff:.4f}, rel={rel_diff:.4%}); primary source retained."
                        ),
                        "reconciled_with": json.dumps({"primary": primary["source_id"], **peer_info}),
                        "approval_status": "not_eligible",
                        "validation_status": peer["validation_status"],
                        "supersedes_observation_id": None,
                    }
                )
            else:
                has_conflict = True
                quarantine_cnt += 1
                conflicts_out.append(
                    {
                        "company_id": cid,
                        "period_id": pid,
                        "metric_id": mid,
                        "reporting_scope": rscope,
                        "primary_source": primary["source_id"],
                        "primary_value": primary["canonical_value"],
                        "peer_source": peer["source_id"],
                        "peer_value": peer["canonical_value"],
                        "abs_diff": round(abs_diff, 6),
                        "rel_diff": round(rel_diff, 6),
                    }
                )
                updates.append(
                    {
                        "staged_id": peer["staged_id"],
                        "reconciliation_status": "quarantined_conflict",
                        "reconciliation_notes": (
                            f"Unresolved conflict with {primary['source_id']} ({peer['canonical_value']} vs {primary['canonical_value']}, "
                            f"abs={abs_diff:.4f}, rel={rel_diff:.4%})."
                        ),
                        "reconciled_with": json.dumps({"conflict_with": primary["source_id"], **peer_info}),
                        "approval_status": "not_eligible",
                        "validation_status": "quarantined",
                        "supersedes_observation_id": None,
                    }
                )

        # Also check primary against existing verified warehouse row if present!
        supersedes_id = None
        if baseline is not None and not has_conflict:
            b_abs, b_rel = _compute_diffs(primary["canonical_value"], baseline["canonical_value"])
            base_pub = str(baseline.get("publication_date") or "")
            cand_pub = str(primary.get("publication_date") or "")
            prec_c = reg.source_precedence(primary["source_type"])
            prec_b = reg.source_precedence(baseline.get("source_type") or "")
            newer_same_source_restatement = (
                b_abs > 1e-6
                and bool(cand_pub)
                and cand_pub > base_pub
                and prec_c >= prec_b
                and primary["source_type"] == (baseline.get("source_type") or "")
            )
            if b_abs <= 1e-6 or (not newer_same_source_restatement and (b_abs <= tol_abs or b_rel <= tol_rel)):
                has_match = True
                peer_summaries.append(
                    {
                        "warehouse_observation_id": baseline["observation_id"],
                        "value": baseline["canonical_value"],
                        "abs_diff": round(b_abs, 6),
                        "rel_diff": round(b_rel, 6),
                    }
                )
            elif newer_same_source_restatement or (cand_pub and cand_pub > base_pub and prec_c >= prec_b) or (prec_c > prec_b and primary.get("version_number", 1) > 1):
                has_restatement = True
                supersedes_id = baseline["observation_id"]
                peer_summaries.append(
                    {
                        "warehouse_restatement_of": baseline["observation_id"],
                        "prior_value": baseline["canonical_value"],
                        "new_value": primary["canonical_value"],
                        "abs_diff": round(b_abs, 6),
                        "rel_diff": round(b_rel, 6),
                    }
                )
            else:
                has_conflict = True
                conflicts_out.append(
                    {
                        "company_id": cid,
                        "period_id": pid,
                        "metric_id": mid,
                        "reporting_scope": rscope,
                        "warehouse_source": baseline["source_id"],
                        "warehouse_value": baseline["canonical_value"],
                        "peer_source": primary["source_id"],
                        "peer_value": primary["canonical_value"],
                        "abs_diff": round(b_abs, 6),
                        "rel_diff": round(b_rel, 6),
                    }
                )

        if has_conflict:
            quarantine_cnt += 1
            p_status = "quarantined_conflict"
            p_note = f"Quarantined unresolved discrepancy across sources/warehouse ({peer_summaries})."
            p_val_status = "quarantined"
            p_app_status = "not_eligible"
        elif has_restatement:
            restate_cnt += 1
            p_status = "restatement_pending"
            p_note = f"Restatement awaiting explicit authorization ({peer_summaries})."
            p_val_status = primary["validation_status"]
            p_app_status = "pending" if primary["approval_status"] in {"pending", "not_eligible"} else primary["approval_status"]
        elif has_prec_win:
            prec_win_cnt += 1
            p_status = "primary_wins"
            p_note = f"Primary source precedence applied over secondary disclosure ({peer_summaries})."
            p_val_status = primary["validation_status"]
            p_app_status = "pending" if primary["approval_status"] == "not_eligible" else primary["approval_status"]
        elif has_match:
            match_cnt += 1
            p_status = "reconciled_match"
            p_note = f"Reconciled within configured tolerances ({peer_summaries})."
            p_val_status = primary["validation_status"]
            p_app_status = "pending" if primary["approval_status"] == "not_eligible" else primary["approval_status"]
        else:
            single_cnt += 1
            p_status = "single_source_verified"
            p_note = "Single authoritative verified source staged; awaiting approval."
            p_val_status = primary["validation_status"]
            p_app_status = primary["approval_status"]

        updates.append(
            {
                "staged_id": primary["staged_id"],
                "reconciliation_status": p_status,
                "reconciliation_notes": p_note,
                "reconciled_with": json.dumps(peer_summaries),
                "approval_status": p_app_status,
                "validation_status": p_val_status,
                "supersedes_observation_id": supersedes_id,
            }
        )

    if not dry_run and updates:
        with ledger.connect() as conn:
            conn.executemany(
                """
                UPDATE staged_observations
                SET reconciliation_status = ?,
                    reconciliation_notes = ?,
                    reconciled_with = ?,
                    approval_status = ?,
                    validation_status = ?,
                    supersedes_observation_id = ?
                WHERE staged_id = ?
                """,
                [
                    (
                        u["reconciliation_status"],
                        u["reconciliation_notes"],
                        u["reconciled_with"],
                        u["approval_status"],
                        u["validation_status"],
                        u["supersedes_observation_id"],
                        u["staged_id"],
                    )
                    for u in updates
                ],
            )

    return ReconciliationResult(
        groups_evaluated=len(groups),
        single_source_verified=single_cnt,
        reconciled_matches=match_cnt,
        primary_precedence_wins=prec_win_cnt,
        duplicates_superseded=dup_cnt,
        restatements_detected=restate_cnt,
        quarantined_conflicts=quarantine_cnt,
        restricted_agreement_blocked=restricted_block_cnt,
        incompatible_comparisons=tuple(incompatibles),
        conflict_details=tuple(conflicts_out),
    )
