"""Part 4 end-to-end 20-question cross-source & operational evaluation suite."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import time
from typing import Any

from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.llm import LLMProvider, MockLLMProvider, build_llm_provider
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


def _resolve_eval_llm_provider(mode: str) -> tuple[LLMProvider | None, str | None]:
    if mode == "mock_llm":
        return MockLLMProvider(), None
    if mode == "live_llm":
        prov_name = os.environ.get("QUANTOUR_LLM_PROVIDER", "auto").strip().lower()
        gem_key = os.environ.get("QUANTOUR_GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        groq_key = os.environ.get("QUANTOUR_GROQ_API_KEY") or os.environ.get("GROQ_API_KEY")
        ollama_url = os.environ.get("QUANTOUR_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        prov = build_llm_provider(
            provider=prov_name,
            gemini_api_key=gem_key,
            groq_api_key=groq_key,
            ollama_base_url=ollama_url,
        )
        if not prov.is_available():
            return None, "No live Gemini, Groq, or Ollama provider credentials are configured."
        if prov.provider_name == "ollama":
            from quantour.intelligence.llm import probe_llm_provider_connection

            probe = probe_llm_provider_connection(prov)
            if not probe.get("ok"):
                return None, str(probe.get("message") or "Local Ollama server is unavailable.")
        return prov, None
    return None, None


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

    llm_prov, blocked_reason = _resolve_eval_llm_provider(mode)
    if blocked_reason is not None:
        return {
            "benchmark_version": "part4-unified-v1",
            "evaluation_mode": mode,
            "status": "blocked_missing_credentials",
            "blocked_reason": blocked_reason,
            "external_llm_used": False,
            "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
            "total_cases": len(cases),
            "passed_cases": 0,
            "pass_rate_pct": 0.0,
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "results": [
                {"case_id": c["case_id"], "category": c["category"], "passed": False, "detail": blocked_reason}
                for c in cases
            ],
        }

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

    _strict_tool_expectations: dict[str, tuple[set[str], set[str]]] = {
        "p4_q01_hdfc_icici_quarterly": ({"answered"}, {"compare_companies_head_to_head", "benchmark_peers_with_aggregates", "lookup_metric_timeseries", "run_constrained_sql"}),
        "p4_q03_corporate_actions": ({"answered"}, {"get_corporate_action_analytics"}),
        "p4_q04_earnings_release_summary": ({"answered"}, {"search_corporate_and_base_rag", "get_earnings_release_digest"}),
        "p4_q05_telecom_sub_growth": ({"answered"}, {"analyze_telecom_regulatory"}),
        "p4_q06_system_deposit_vs_credit": ({"answered"}, {"analyze_banking_system"}),
        "p4_q07_fx_reference_rate": ({"answered"}, {"analyze_fx_reference"}),
        "p4_q08_rbi_policy_history": ({"answered"}, {"analyze_monetary_policy"}),
        "p4_q09_banking_liquidity": ({"answered"}, {"analyze_banking_liquidity"}),
        "p4_q11_earnings_market_reaction": ({"answered"}, {"analyze_entity_event_reactions"}),
        "p4_q12_missing_validation_audit": ({"answered", "partial"}, {"run_constrained_sql"}),
        "p4_q16_provider_freshness": ({"answered"}, {"get_platform_operations_freshness"}),
        "p4_q18_conflicting_disclosures": ({"answered"}, {"list_corporate_events", "get_earnings_release_digest"}),
        "p4_q19_official_evidence_retrieval": ({"answered"}, {"search_regulatory_documents"}),
    }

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
        elif cid == "p4_q02_hdfc_vs_nifty_bank":
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=(mode != "deterministic"))
            if m_db.is_file():
                ok = ans.status == "answered" and ans.tool_invocation.tool_name == "compare_market_performance"
            else:
                ok = ans.status in {"answered", "abstained"} and bool(ans.interpretation)
            detail = f"status={ans.status} tool={ans.tool_invocation.tool_name}"
        elif cid == "p4_q20_invalid_scope_comparison":
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=False)
            ok = ans.status in {"abstained", "needs_clarification"} and any(
                k in (ans.interpretation + " " + " ".join(ans.limitations)).lower()
                for k in ("scope", "incompat", "consolidated", "mobile", "operator")
            )
            detail = f"status={ans.status} tool={ans.tool_invocation.tool_name}"
        else:
            ans = orch.answer(q, db_path=f_db, allow_llm_synthesis=(mode != "deterministic"))
            exp_statuses, exp_tools = _strict_tool_expectations[cid]
            tname = str(ans.tool_invocation.tool_name or "")
            ok = ans.status in exp_statuses and tname in exp_tools and bool(ans.interpretation)
            if cid == "p4_q01_hdfc_icici_quarterly":
                ok = ok and "banking_standalone" in ans.scope_groups
            elif cid == "p4_q04_earnings_release_summary":
                ok = ok and (len(ans.citations) >= 1 or ans.row_count >= 1)
            elif cid == "p4_q16_provider_freshness":
                ok = ok and ("bse_corporate" in ans.interpretation.lower() or "fbil" in ans.interpretation.lower())
            detail = f"status={ans.status} tool={tname}"

        if ok:
            passed += 1
        results.append({"case_id": cid, "category": case["category"], "passed": ok, "detail": detail})

    return {
        "benchmark_version": "part4-unified-v1",
        "evaluation_mode": mode,
        "status": "completed",
        "external_llm_used": mode == "live_llm" and bool(llm_prov and llm_prov.is_external),
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "passed_cases": passed,
        "pass_rate_pct": round((passed / len(cases)) * 100.0, 2) if cases else 0.0,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "results": results,
    }
