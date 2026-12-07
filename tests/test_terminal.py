"""Focused tests for optional terminal display and filter behavior."""

import asyncio

import httpx
import pytest

pytest.importorskip("textual")

from textual.app import App
from textual.widgets import DataTable, Input, Select, Static, TabbedContent

from quantour.terminal.app import QuantourTerminal, remote_base
from quantour.terminal.chart import Canvas, Chart, axis_ticks, curve, draw_bars, draw_series, monotone_slopes
from quantour.terminal.present import comparable_trends


def test_comparable_chart_keeps_scope_boundaries_and_gaps():
    rows = [
        {"company_id": "bank", "reporting_scope": "standalone", "period": "Q1", "value": 3.7, "status": "ok"},
        {"company_id": "bank", "reporting_scope": "standalone", "period": "Q2", "value": 9.9, "status": "quarantined"},
        {"company_id": "bank", "reporting_scope": "standalone", "period": "Q3", "value": 3.9, "status": "ok"},
        {"company_id": "bank", "reporting_scope": "consolidated", "period": "Q2", "value": 4.3, "status": "ok"},
    ]
    assert comparable_trends(rows, ["Q1", "Q2", "Q3"], {"bank": "Bank"}) == {
        "Bank · Standalone": [3.7, None, 3.9],
        "Bank · Consolidated": [None, 4.3, None],
    }


def test_remote_api_base_accepts_service_and_versioned_urls():
    for url in ("https://example.test", "https://example.test/api/v1/"):
        assert remote_base(url) == "https://example.test/api/v1/"
    with pytest.raises(ValueError):
        remote_base("example.test")


def test_trend_curves_preserve_observations_and_break_at_missing_quarters():
    values = [100.0, 126.0, 128.0, 120.0, 120.0, 154.0]
    slopes = monotone_slopes(values)
    for index, (left, right) in enumerate(zip(values, values[1:])):
        assert curve(values, index=index, t=0, slopes=slopes) == pytest.approx(left)
        assert curve(values, index=index, t=1, slopes=slopes) == pytest.approx(right)
        for step in range(1, 10):
            assert min(left, right) <= curve(values, index=index, t=step / 10, slopes=slopes) <= max(left, right)

    canvas = Canvas(20, 8)
    draw_series(canvas, (10.0, None, 20.0), [2, 14, 26], lambda val: round(val), "cyan", 2)
    assert len(canvas.markers) == 2
    assert canvas.dots == {}


def test_signed_bars_extend_from_zero_in_the_correct_direction():
    canvas = Canvas(20, 8)
    draw_bars(canvas, (11.0, -12.0, None), [7, 19, 33], lambda val: 15 - round(val),
              "cyan", series_index=0, series_count=1)
    assert canvas.glyph(3, 1, bars=True)
    assert canvas.glyph(9, 6, bars=True)
    assert canvas.glyph(3, 6, bars=True) is None
    assert canvas.glyph(9, 1, bars=True) is None
    assert canvas.glyph(16, 4, bars=True) is None
    bounds = axis_ticks([11, -12], bars=True, steps=5)
    assert bounds[0] <= -12 < 0 < 11 <= bounds[-1]
    assert axis_ticks([11], bars=True, steps=5)[0] == 0


def test_chart_inspection_shows_reported_values():
    class ChartApp(App):
        def compose(self):
            yield Chart(id="sample")

        def on_mount(self):
            self.query_one(Chart).draw(["Q1", "Q2", "Q3"], {"Sample": [8.2, None, 12.4]}, "%")

    async def exercise():
        app = ChartApp()
        async with app.run_test(size=(55, 16)) as pilot:
            chart = app.query_one(Chart)
            chart.focus()
            assert "12.4" in chart.render().plain.splitlines()[1]
            await pilot.press("left")
            assert "—" in chart.render().plain.splitlines()[1]
            await pilot.press("left")
            assert "8.2" in chart.render().plain.splitlines()[1]
            await pilot.press("home")
            assert chart.selected == 0
            await pilot.press("end")
            assert chart.selected == 2
            chart.render()
            horizontal_padding = chart.content_region.x - chart.region.x
            vertical_padding = chart.content_region.y - chart.region.y
            await pilot.click(chart, offset=(horizontal_padding + chart._click_targets[0], vertical_padding + 4))
            assert chart.selected == 0

    asyncio.run(exercise())


def test_terminal_switches_scopes_with_a_compatible_metric():
    metrics = [
        {"metric_id": "arpu", "metric_name": "ARPU", "observed_scope_groups": ["india_operator_reported"]},
        {"metric_id": "market_share", "metric_name": "Market share", "observed_scope_groups": ["trai_regulatory_wireless"]},
    ]
    scopes = [{"scope_group": m["observed_scope_groups"][0], "observed_metrics": [m["metric_id"]]} for m in metrics]
    fixtures = {
        "health": {"database_ready": True, "is_synthetic_demo": False,
                   "data_origin": "local_research", "dataset_version": "test"},
        "industries": {"items": [{"industry_id": "telecom", "industry_name": "Telecom"}]},
        "industries/telecom/periods": {"items": [
            {"period_seq": 1, "period_id": "2026-Q2", "period_label": "Jun 2026"},
            {"period_seq": 2, "period_id": "2026-Q3", "period_label": "Sep 2026"},
        ]},
        "industries/telecom/companies": {"items": []},
        "industries/telecom/scopes": {"scope_groups": scopes},
        "industries/telecom/metrics": {"items": metrics},
        "analytics/benchmarks": {"rankings": [], "diagnostics": [], "formula": "", "unit": "PERCENT"},
        "analytics/timeseries": {"growth_series": [], "unit": "PERCENT"},
        "analytics/market-overview": {
            "headline_kpis": {
                "covered_market_label": "Covered peers",
                **{name: {"unit": "PERCENT"} for name in
                   ("revenue_aggregate", "subscribers_aggregate", "ebitda_aggregate", "ebitda_margin_weighted")},
            },
            "top_insights": [], "diagnostics": [],
        },
        "evidence/sources": {"items": []},
        "quality/overview": {
            "counts": {"coverage_cells_total": 1, "source_provenance_count": 0,
                       "validation_errors": 0, "validation_warnings": 0},
            "value_state_breakdown": [{"value_state": "unrecorded_gap", "count": 1}],
            "coverage_matrix": [
                {"period_id": "2026-Q3", "scope_group": "trai_regulatory_wireless", "coverage_status": "unrecorded_gap",
                 "company_name": "Carrier", "metric_name": "Market share", "review_reasons": None,
                 "null_reason_type": None},
            ],
            "validation_issues": [],
        },
    }
    requests = []

    def respond(request):
        path = request.url.path.removeprefix("/api/v1/")
        requests.append((path, dict(request.url.params)))
        return httpx.Response(200, json=fixtures[path])

    async def exercise():
        async with httpx.AsyncClient(base_url="http://test/api/v1/", transport=httpx.MockTransport(respond)) as api:
            app = QuantourTerminal(api, location="Test")
            async with app.run_test(size=(120, 36)) as pilot:
                async def await_filter_status(expected):
                    async with asyncio.timeout(5):
                        while expected not in str(app.query_one("#status", Static).content):
                            await pilot.pause(0.05)

                await await_filter_status("India operator reported")
                await pilot.press("f3")
                app.query_one("#filing-query", Input).focus()
                await pilot.pause()
                await pilot.press("f2")
                assert app.query_one(TabbedContent).active == "peers"
                assert app.selection.metric == "arpu"
                app.query_one("#scope", Select).value = "trai_regulatory_wireless"
                await await_filter_status("TRAI wireless")
                assert app.selection.metric == "market_share"
                benchmark_requests = [p for path, p in requests if path == "analytics/benchmarks"]
                assert benchmark_requests[-1] == {
                    "industry_id": "telecom", "scope_group": "trai_regulatory_wireless",
                    "metric_id": "market_share", "period_id": "2026-Q3",
                }
                await pilot.press("f6")
                await await_filter_status("TRAI wireless")
                assert app.query_one("#gap-table", DataTable).row_count == 1

    asyncio.run(exercise())
