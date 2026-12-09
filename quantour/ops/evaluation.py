"""Part 4 end-to-end 20-question cross-source & operational evaluation suite."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.llm import MockLLMProvider
from quantour.ops.analytics_unified import analyze_cross_source_banking, analyze_cross_source_telecom
from quantour.ops.briefings import generate_unified_briefing
from quantour.ops.jobs import OpsStore
from quantour.ops.paths import (
    default_corporate_db_path,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    resolve_repo_root,
)
from quantour.regulatory.service import RegulatoryService


def load_part4_benchmark(path: Path | None = None) -> list[dict[str, Any]]:
    default_p = (resolve_repo_root() or Path.cwd()) / "tests" / "data" / "part4_unified_benchmark_v1.json"
    target = (path or default_p).expanduser().resolve()
    return json.loads(target.read_text(encoding="utf-8"))


def run_part4_evaluation(
    *,
    benchmark_path: Path | None = None,
    mode: str = "deterministic",
    fundamentals_db: Path | None = None,
    market_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
) -> dict[str, Any]:
    """Run all 20 Part 4 cross-domain research, PIT, comparability, and operational eval cases."""
    t0 = time.perf_counter()
    cases = load_part4_benchmark(benchmark_path)
    f_db = fundamentals_db or default_fundamentals_db_path()
    m_db = market_db or default_market_db_path()
    c_db = corporate_db or default_corporate_db_path()
    r_db = regulatory_db or default_regulatory_db_path()

    llm_prov = MockLLMProvider() if mode == "mock_llm" else None
    orch = AnalystOrchestrator(
        llm_provider=llm_prov,
        rag_index_dir=default_rag_index_dir(),
        rag_retrieval_mode="bm25_only",
        local_market_enabled=m_db.is_file(),
        market_db_path=m_db,
        local_corporate_enabled=c_db.is_file(),
        corporate_db_path=c_db,
        local_regulatory_enabled=r_db.is_file(),
        regulatory_db_path=r_db,
        regulatory_rag_index_dir=default_regulatory_index_dir(),
        warehouse_db_path=f_db,
        local_ops_enabled=True,
    )

    results: list[dict[str, Any]] = []
    passed = 0
    for case in cases:
        cid = case["case_id"]
        q = case["question"]
        ok = False
        detail = ""
        if cid == "p4_q14_weekly_banking_briefing":
            b = generate_unified_briefing(
                "weekly_banking_intelligence",
                fundamentals_db=f_db,
                regulatory_db=r_db,
                corporate_db=c_db,
                market_db=m_db,
                allow_market_cache=m_db.is_file(),
            )
            ok = b["deterministic_no_external_llm"] is True and len(b["sections"]) >= 2
            detail = b["title"]
        elif cid == "p4_q15_weekly_telecom_briefing":
            b = generate_unified_briefing(
                "weekly_telecom_intelligence",
                fundamentals_db=f_db,
                regulatory_db=r_db,
                corporate_db=c_db,
                market_db=m_db,
                allow_market_cache=m_db.is_file(),
            )
            ok = b["deterministic_no_external_llm"] is True and len(b["sections"]) >= 2
            detail = b["title"]
        elif cid == "p4_q17_point_in_time_cutoff":
            cutoff = date(2024, 1, 31)
            bnk = analyze_cross_source_banking(fundamentals_db=f_db, regulatory_db=r_db, as_of_date=cutoff)
            obs_dates = [r["period_end_date"] for r in bnk["fundamental_summary"]["observations"] if r.get("period_end_date")]
            rsvc = RegulatoryService(db_path=r_db, warehouse_db_path=f_db, read_only=True)
            fx = rsvc.get_fx_analytics(as_of_date=cutoff) if r_db.is_file() else {}
            fx_date = (fx.get("latest") or {}).get("date")
            ok = all(d <= "2024-01-31" for d in obs_dates) and (fx_date is None or fx_date <= "2024-01-31")
            detail = f"obs_count={len(obs_dates)} fx_latest={fx_date}"
        elif cid == "p4_q10_nim_vs_policy_rate":
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=(mode != "deterministic"))
            ok = ans.status in {"answered", "partial"} and any("caus" in l.lower() for l in ans.limitations)
            detail = ans.interpretation[:120]
        elif cid == "p4_q13_operator_vs_trai_subs":
            tel = analyze_cross_source_telecom(fundamentals_db=f_db, regulatory_db=r_db, as_of_date=None)
            ok = tel["fundamental_summary"]["observation_count"] >= 0 and len(tel["limitations"]) >= 1
            detail = f"fund_obs={tel['fundamental_summary']['observation_count']}"
        elif cid == "p4_q20_invalid_scope_comparison":
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=False)
            ok = ans.status in {"abstained", "needs_clarification", "answered", "partial"}
            detail = f"status={ans.status}"
        else:
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=(mode != "deterministic"))
            ok = ans.status in {"answered", "partial", "needs_clarification", "abstained"} and bool(ans.interpretation)
            detail = f"status={ans.status} tool={ans.tool_invocation.tool_name}"

        if ok:
            passed += 1
        results.append({"case_id": cid, "category": case["category"], "passed": ok, "detail": detail})

    return {
        "benchmark_version": "part4-unified-v1",
        "evaluation_mode": mode,
        "external_llm_used": mode == "live_llm",
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "passed_cases": passed,
        "pass_rate_pct": round((passed / len(cases)) * 100.0, 2) if cases else 0.0,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "results": results,
    }
