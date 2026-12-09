"""Run a keyboard-driven Quantour workstation with locally rendered charts."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.theme import Theme
from textual.widgets import Button, DataTable, Footer, Input, Label, Select, Static, TabbedContent, TabPane

from quantour.terminal.chart import Chart
from quantour.terminal.present import (
    block_bars, comparable_trends, label, link, number, numeric, panel, section, table, unit,
    value_with_unit,
)

VIEWS = ("markets", "peers", "filings", "analyst", "reports", "quality", "evaluation", "watch", "corporate", "regulatory", "operations")
DEFAULT_METRIC = {"telecom": "arpu", "banking": "net_interest_margin"}
SHORT_METRIC = {"arpu": "ARPU", "net_interest_margin": "Net interest margin"}
PRIMARY_SCOPE = {"telecom": "india_operator_reported", "banking": "banking_standalone"}
SCOPE_LABELS = {
    "india_operator_reported": "India operator reported",
    "jpl_digital_consolidated": "Jio Platforms consolidated",
    "airtel_consolidated_group": "Airtel global consolidated",
    "pre_indas116_cash": "Pre-Ind AS 116 cash",
    "trai_regulatory_wireless": "TRAI wireless",
    "trai_regulatory_mobile": "TRAI mobile only",
    "trai_regulatory_rural_wireless": "TRAI rural wireless",
    "banking_standalone": "Bank standalone",
    "banking_consolidated": "Bank consolidated",
    "hdfc_non_annualised_roa": "HDFC non-annualised ROA",
}


class RequestFailed(Exception):
    """An API failure with a message suitable for the terminal status bar."""


@dataclass(frozen=True)
class Selection:
    industry: str
    period: str
    scope: str
    metric: str

    @property
    def analytics(self) -> dict[str, str]:
        return {"industry_id": self.industry, "scope_group": self.scope}

    @property
    def benchmark(self) -> dict[str, str]:
        return {**self.analytics, "metric_id": self.metric, "period_id": self.period}


class QuantourTerminal(App[None]):
    TITLE = "Quantour Terminal"
    BINDINGS = [
        *(Binding(f"f{i}", f"view('{name}')", name.title(), priority=True)
          for i, name in enumerate(VIEWS, 1)),
        Binding("ctrl+r", "reload", "Reload", priority=True),
        Binding("ctrl+k", "global_search", "Search", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    CSS = """
    Screen { background: #0b111b; color: #d9e6f6; }
    #masthead { height: 3; padding: 0 2; background: #101c2d; border-bottom: solid #263b52; }
    #brand { width: 27; content-align: left middle; color: #7adbf8; text-style: bold; }
    #connection { width: 1fr; content-align: right middle; }
    #filters { height: 5; padding: 0 1; }
    .filter { width: 1fr; height: 5; margin: 0 1; }
    .filter Label { color: #92a9c3; height: 1; }
    Select { width: 1fr; }
    TabbedContent { height: 1fr; }
    TabPane { padding: 0 1; }
    TabPane VerticalScroll { height: 1fr; }
    Tabs { background: #0f1a29; }
    Tab { padding: 0 1; }
    Tab.-active { color: #0b111b; background: #7adbf8; text-style: bold; }
    .plot-row { height: 49vh; min-height: 12; max-height: 25; }
    .plot-wide { width: 3fr; }
    .plot-narrow { width: 2fr; margin-left: 1; }
    #analyst-chart, #report-chart { height: 20; }
    #report-figures { height: auto; }
    .pane { border: solid #344b65; padding: 0 1; height: auto; min-height: 3; }
    DataTable { border: solid #344b65; height: auto; max-height: 15; min-height: 3; }
    Chart, .pane, DataTable { border-title-color: #91b3d0; }
    #peer-table, #sources-table, #report-list { max-height: 11; }
    .input-row { height: 3; }
    .input-row Input { width: 1fr; }
    .input-row Button { width: auto; min-width: 14; margin-left: 1; }
    .input-row Select { width: 1fr; }
    #status { height: 1; padding: 0 1; background: #152336; color: #bbd0e7; }
    Footer { background: #101c2d; }
    """

    def __init__(self, api: httpx.AsyncClient, *, location: str) -> None:
        super().__init__()
        self.api = api
        self.location = location
        self.ready = False
        self.catalog_industry = ""
        self.periods: list[dict] = []
        self.metrics: list[dict] = []
        self.companies: dict[str, str] = {}
        self.source_rows: list[dict] = []
        self.templates: dict[str, dict] = {}
        self.report_figures: dict[str, dict] = {}
        self.results_for: dict[str, Selection] = {}
        self.watch_instruments: list[dict] = []
        self.market_worker = None
        self.register_theme(Theme(
            name="quantour", primary="#7adbf8", accent="#f5b573", foreground="#d9e6f6",
            background="#0b111b", surface="#111b2a", panel="#172538", success="#7bddae",
            warning="#f5b573", error="#ff8d92", dark=True,
        ))
        self.theme = "quantour"

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Static("QUANTOUR / TERMINAL", id="brand")
            yield Static(Text(self.location), id="connection")
        with Horizontal(id="filters"):
            for caption, key in (("Industry", "industry"), ("Reporting quarter", "period"),
                                 ("Accounting scope", "scope"), ("Metric", "metric")):
                with Vertical(classes="filter"):
                    yield Label(caption)
                    yield Select([], id=key, disabled=True, prompt=caption)
        with TabbedContent(id="workspaces"):
            with TabPane("Markets", id="markets"):
                with VerticalScroll():
                    with Horizontal(classes="plot-row"):
                        yield Chart(id="metric-trend", classes="plot-wide")
                        yield Chart(id="quarter-bars", classes="plot-narrow")
                    yield Static(id="market-kpis", classes="pane")
                    yield Static(id="market-notes", classes="pane")
            with TabPane("Peers", id="peers"):
                with VerticalScroll():
                    yield DataTable(id="peer-table", cursor_type="row", zebra_stripes=True)
                    yield DataTable(id="history-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="peer-source", classes="pane")
            with TabPane("Filings", id="filings"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Input(placeholder="Search filing text", max_length=500, id="filing-query")
                        yield Button("Search", id="search-filings")
                        yield Button("Browse", id="browse-filings")
                    yield DataTable(id="sources-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="source-detail", classes="pane")
            with TabPane("Analyst", id="analyst"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Input(placeholder="Ask about filings, margins or historical trends…", max_length=2000, id="question")
                        yield Button("Ask", id="ask", variant="primary")
                    yield Static(id="analyst-answer", classes="pane")
                    yield Chart(id="analyst-chart")
                    yield DataTable(id="analyst-data", zebra_stripes=True)
            with TabPane("Reports", id="reports"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Select([], id="report-template", prompt="Report template")
                        yield Button("Generate", id="generate-report", variant="primary")
                    yield DataTable(id="report-list", cursor_type="row", zebra_stripes=True)
                    with Vertical(id="report-figures"):
                        yield Select([], id="report-figure", prompt="Report figure")
                        yield Chart(id="report-chart")
                    yield Static(id="report-content", classes="pane")
            with TabPane("Quality", id="quality"):
                with VerticalScroll():
                    yield Static(id="coverage", classes="pane")
                    yield DataTable(id="gap-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="quality-notes", classes="pane")
            with TabPane("Evaluation", id="evaluation"):
                with VerticalScroll():
                    yield Static(id="score-chart", classes="pane")
                    yield DataTable(id="score-table", cursor_type="row", zebra_stripes=True)
                    yield DataTable(id="case-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Watch", id="watch"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Input(placeholder="Filter ticker or name…", id="watch-filter")
                        yield Select([("Jio Platforms (JPL.NS)", "JPL.NS")],
                                     value="JPL.NS", allow_blank=False, id="watch-symbol")
                        yield Select(
                            [
                                ("1m", "1m"),
                                ("2m", "2m"),
                                ("5m", "5m"),
                                ("15m", "15m"),
                                ("30m", "30m"),
                                ("1h", "1h"),
                                ("1d", "1d"),
                                ("1wk", "1wk"),
                                ("1mo", "1mo"),
                            ],
                            value="5m",
                            allow_blank=False,
                            id="watch-interval",
                        )
                        yield Button("Refresh", id="refresh-watch", variant="primary")
                        yield Button("Auto: ON", id="watch-auto")
                    yield Static(id="watch-quote", classes="pane")
                    with Horizontal(classes="plot-row"):
                        yield Chart(id="watch-price", classes="plot-wide")
                        yield Chart(id="watch-volume", classes="plot-narrow")
                    yield Static(id="watch-indicators", classes="pane")
                    yield Static(id="watch-compare", classes="pane")
                    yield DataTable(id="watch-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Corporate", id="corporate"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Select(
                            [
                                ("All Entities", "all"),
                                ("Bharti Airtel (airtel)", "airtel"),
                                ("Jio Platforms (jio)", "jio"),
                                ("Reliance Industries (reliance)", "reliance"),
                                ("Vodafone Idea (vi)", "vi"),
                                ("HDFC Bank (hdfc)", "hdfc"),
                                ("ICICI Bank (icici)", "icici"),
                                ("Axis Bank (axis)", "axis"),
                            ],
                            value="hdfc",
                            allow_blank=False,
                            id="corp-entity",
                        )
                        yield Select(
                            [
                                ("Disclosure Feed", "feed"),
                                ("Actions & Yield", "actions"),
                                ("Earnings & Calendar", "earnings"),
                                ("Event Reactions", "reactions"),
                                ("Documents & RAG", "documents"),
                                ("Providers & BSE 403", "coverage"),
                            ],
                            value="feed",
                            allow_blank=False,
                            id="corp-section",
                        )
                        yield Input(placeholder="Filter / search corporate docs…", max_length=300, id="corp-query")
                        yield Button("Go", id="corp-go", variant="primary")
                    yield Static(id="corp-summary", classes="pane")
                    yield DataTable(id="corp-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="corp-detail", classes="pane")
            with TabPane("Macro & Reg", id="regulatory"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Select(
                            [
                                ("FX Reference Rates (FBIL/RBI)", "fx"),
                                ("Monetary Policy & NIM", "policy"),
                                ("System Liquidity & Overnight", "liquidity"),
                                ("G-Sec Yield Curve & T-Bills", "yields"),
                                ("Banking System & Reserves", "banking"),
                                ("Sectoral Bank Credit", "sectoral"),
                                ("TRAI Monthly & QPIR Telecom", "telecom"),
                                ("Regulatory Docs & Search", "documents"),
                                ("Dataset Freshness & Audit", "freshness"),
                            ],
                            value="fx",
                            allow_blank=False,
                            id="reg-section",
                        )
                        yield Input(placeholder="Search regulatory PDFs / enter series filter…", max_length=300, id="reg-query")
                        yield Button("Go", id="reg-go", variant="primary")
                    yield Static(id="reg-summary", classes="pane")
                    yield DataTable(id="reg-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="reg-detail", classes="pane")
            with TabPane("Operations", id="operations"):
                with VerticalScroll():
                    with Horizontal(classes="input-row"):
                        yield Select(
                            [
                                ("Overview & Freshness", "freshness"),
                                ("Providers (17 Unified)", "providers"),
                                ("Jobs & Backfill Queue", "jobs"),
                                ("Dataset & RAG Versions", "versions"),
                                ("Global Unified Search", "search"),
                                ("Pending Review Queue", "review"),
                            ],
                            value="freshness",
                            allow_blank=False,
                            id="ops-section",
                        )
                        yield Input(placeholder="Global search (Reliance, Jio, Repo rate, ARPU, doc...)", max_length=300, id="ops-search")
                        yield Button("Go", id="ops-go", variant="primary")
                        yield Button("Sync All", id="ops-sync")
                    yield Static(id="ops-summary", classes="pane")
                    yield DataTable(id="ops-table", cursor_type="row", zebra_stripes=True)
                    yield Static(id="ops-detail", classes="pane")
        yield Static("Connecting…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.watch_auto_refresh = True
        self.query_one("#analyst-chart", Chart).display = False
        self.query_one("#analyst-data", DataTable).display = False
        self.query_one("#report-figures", Vertical).display = False
        self.set_interval(15, self._auto_watch_tick)
        self.connect()

    def _auto_watch_tick(self) -> None:
        if getattr(self, "watch_auto_refresh", True):
            self.refresh_active_watch()

    def set_status(self, message: str, *, error: bool = False) -> None:
        if not self.is_running or not self.query("#status"):
            return
        self.query_one("#status", Static).update(Text(message, style="#ff8d92" if error else ""))

    def show(self, widget: str, title: str, content: Text | str) -> None:
        if not self.is_running or not self.query(f"#{widget}"):
            return
        panel(self.query_one(f"#{widget}", Static), title, content)

    def grid(self, name: str, title: str, heads: tuple, rows=(), *, keys=None) -> None:
        if not self.is_running or not self.query(f"#{name}"):
            return
        widget = self.query_one(f"#{name}", DataTable)
        widget.border_title = title
        table(widget, heads, rows, keys=keys)

    async def request(self, path: str, params=None, *, body=None) -> dict:
        try:
            if body is None:
                response = await self.api.get(path, params=params)
            else:
                response = await self.api.post(path, json=body)
        except httpx.RequestError as exc:
            raise RequestFailed(f"Could not reach the API ({type(exc).__name__}). Press Ctrl+R to retry.") from exc
        if not response.is_success:
            try:
                payload = response.json()
                reason = payload.get("error", {}).get("message") or payload.get("detail") or ""
                if isinstance(reason, list):
                    reason = "; ".join(str(item.get("msg", "")) for item in reason)
            except (ValueError, AttributeError):
                reason = ""
            raise RequestFailed(f"{path} · HTTP {response.status_code}  {reason}")
        try:
            return response.json()
        except ValueError as exc:
            raise RequestFailed(f"{path} returned an unreadable response.") from exc

    def choices(self, name: str, options: list[tuple[str, str]], preferred=None) -> None:
        widget = self.query_one(f"#{name}", Select)
        with widget.prevent(Select.Changed):
            widget.set_options(options)
            widget.disabled = not options
            values = [value for _, value in options]
            if values:
                widget.value = preferred if preferred in values else values[0]

    def select(self, name: str):
        return self.query_one(f"#{name}", Select).value

    @property
    def selection(self) -> Selection | None:
        values = [self.select(key) for key in ("industry", "period", "scope", "metric")]
        if not self.ready or self.catalog_industry != values[0] or not all(isinstance(v, str) for v in values):
            return None
        return Selection(*values)

    @work(exclusive=True, group="catalog")
    async def connect(self) -> None:
        self.set_status("Connecting to the warehouse…")
        try:
            health = await self.request("health")
            if not health["database_ready"]:
                raise RequestFailed("The configured warehouse is unavailable. Check the database path or API readiness.")
            industries = await self.request("industries")
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        origin = {"owner_full_data": "Hosted API (Full Data)", "verified_public": "Hosted API (Public Demo)",
                  "local_research": "Local Warehouse"}
        source = "SYNTHETIC DEMO" if health["is_synthetic_demo"] else origin.get(health["data_origin"], label(health["data_origin"]))
        self.query_one("#connection", Static).update(
            Text(f"{self.location}  /  {source}  /  {health['dataset_version']}",
                 style="#f5b573" if health["is_synthetic_demo"] else "#7bddae")
        )
        industry = self.select("industry")
        labels = {"telecom": "Telecom", "banking": "Banking"}
        self.choices("industry", [(labels.get(i["industry_id"], i["industry_name"]), i["industry_id"])
                                  for i in industries["items"]],
                     industry if isinstance(industry, str) else "telecom")
        industry = self.select("industry")
        if isinstance(industry, str):
            await self.load_catalog(industry)
        else:
            self.set_status("This warehouse has no industries.", error=True)

    @work(exclusive=True, group="catalog")
    async def switch_industry(self, industry: str) -> None:
        await self.load_catalog(industry)

    async def load_catalog(self, industry: str) -> None:
        self.workers.cancel_group(self, "view")
        self.workers.cancel_group(self, "research")
        self.ready = False
        self.set_status(f"Loading {label(industry)} catalogue…")
        try:
            periods, companies, scopes, metrics = await asyncio.gather(*(
                self.request(f"industries/{industry}/{kind}")
                for kind in ("periods", "companies", "scopes", "metrics")
            ))
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        same_industry = industry == self.catalog_industry
        self.catalog_industry = industry
        self.periods = sorted(periods["items"], key=lambda row: row["period_seq"])
        self.companies = {item["company_id"]: item["company_name"] for item in companies["items"]}
        self.metrics = metrics["items"]
        period_options = [(p["period_label"], p["period_id"]) for p in reversed(self.periods)]
        previous_period = self.select("period")
        self.choices("period", period_options, previous_period)
        scope_options = [(SCOPE_LABELS.get(s["scope_group"], label(s["scope_group"])), s["scope_group"])
                         for s in scopes["scope_groups"] if s["observed_metrics"]]
        self.choices("scope", scope_options, self.select("scope") if same_industry else PRIMARY_SCOPE.get(industry))
        self.set_metrics(self.select("metric") if same_industry else DEFAULT_METRIC.get(industry))
        self.ready = True
        if self.selection:
            self.load_view()
        else:
            self.set_status("No selectable periods, scopes or metrics in this industry.")

    def set_metrics(self, preferred) -> None:
        scope = self.select("scope")
        options = [(SHORT_METRIC.get(m["metric_id"], m["metric_name"]), m["metric_id"]) for m in self.metrics
                   if scope in m["observed_scope_groups"]]
        self.choices("metric", options, preferred)

    @on(Select.Changed, "#filters Select")
    def filter_changed(self, event: Select.Changed) -> None:
        if not isinstance(event.value, str) or event.value != event.select.value:
            return
        if event.select.id == "industry":
            if event.value != self.catalog_industry:
                self.switch_industry(event.value)
        elif self.ready:
            if event.select.id == "scope":
                self.set_metrics(self.select("metric"))
            self.workers.cancel_group(self, "research")
            self.load_view()

    @on(TabbedContent.TabActivated)
    def tab_changed(self) -> None:
        self.workers.cancel_group(self, "research")
        active = self.query_one("#workspaces", TabbedContent).active
        watching = active == "watch"
        self.query_one("#filters", Horizontal).display = active not in {"watch", "corporate", "regulatory", "operations"}
        if watching:
            self.workers.cancel_group(self, "view")
            self.refresh_active_watch()
        else:
            self.workers.cancel_group(self, "market")
            self.load_view()

    def action_view(self, name: str) -> None:
        tabs = self.query_one("#workspaces", TabbedContent)
        if tabs.active != name:
            self.screen.set_focus(None)
            tabs.active = name

    def action_global_search(self) -> None:
        self.action_view("operations")
        self.query_one("#ops-section", Select).value = "search"
        self.query_one("#ops-search", Input).focus()

    def action_reload(self) -> None:
        active = self.query_one("#workspaces", TabbedContent).active
        if active == "watch":
            self.refresh_active_watch()
        elif active in {"corporate", "regulatory", "operations"}:
            self.load_view()
        else:
            self.connect()

    def refresh_active_watch(self) -> None:
        if self.query_one("#workspaces", TabbedContent).active == "watch" and (
            self.market_worker is None or self.market_worker.is_finished
        ):
            self.market_worker = self.update_market()

    @on(Input.Changed, "#watch-filter")
    def filter_watch_symbols(self, event: Input.Changed) -> None:
        q = event.value.strip().lower()
        items = self.watch_instruments or []
        filtered = [
            (f"{r['display_name']} ({r['symbol']})", r["symbol"])
            for r in items
            if not q or q in r.get("display_name", "").lower() or q in r.get("symbol", "").lower() or q in r.get("group", "").lower()
        ]
        if filtered:
            self.choices("watch-symbol", filtered, self.select("watch-symbol"))

    @on(Button.Pressed, "#watch-auto")
    def toggle_watch_auto(self) -> None:
        self.watch_auto_refresh = not getattr(self, "watch_auto_refresh", True)
        self.query_one("#watch-auto", Button).label = f"Auto: {'ON' if self.watch_auto_refresh else 'OFF'}"

    @on(DataTable.RowSelected, "#watch-table")
    def watch_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key.value:
            self.query_one("#watch-symbol", Select).value = event.row_key.value

    @on(Select.Changed, "#watch Select")
    @on(Button.Pressed, "#refresh-watch")
    def watch_changed(self) -> None:
        if self.query_one("#workspaces", TabbedContent).active == "watch":
            self.market_worker = self.update_market()

    @work(exclusive=True, group="market")
    async def update_market(self) -> None:
        symbol, interval = self.select("watch-symbol"), self.select("watch-interval")
        if not isinstance(symbol, str) or not isinstance(interval, str):
            return
        try:
            market = await self.request("local/market", {"symbol": symbol, "interval": interval})
        except RequestFailed as exc:
            self.show("watch-quote", "Market Watch", str(exc))
            for name in ("watch-price", "watch-volume"):
                self.query_one(f"#{name}", Chart).draw([], {}, "")
            self.show("watch-indicators", "Technical indicators & returns", "Unavailable")
            self.show("watch-compare", "Benchmark & storage status", "Unavailable")
            return

        ind_data = None
        cmp_data = None
        status_data = None
        inst_data = None
        try:
            ind_data, cmp_data, status_data, inst_data = await asyncio.gather(
                self.request("local/market/indicators", {"symbol": symbol, "interval": interval, "include_series": "false"}),
                self.request("local/market/compare", {"symbols": f"{symbol},^NSEI", "benchmark": "^NSEI", "interval": "1d"}),
                self.request("local/market/status"),
                self.request("local/market/instruments"),
            )
        except RequestFailed:
            pass

        quote, bars = market["quote"], market["bars"]
        freshness_raw = market.get("freshness_state") or market["quote_status"]
        status = {
            "streaming": "Streaming tick",
            "live": "Live tick",
            "recently_updated": "Recently updated",
            "delayed": "Delayed quote",
            "snapshot": "Latest snapshot",
            "ok": "Latest snapshot",
            "cached": "Cached snapshot",
            "historical": "Historical close",
            "market_closed": "Market closed (last session)",
            "stale": "Stale snapshot",
            "unavailable": "Quote unavailable",
        }.get(freshness_raw, label(freshness_raw))
        session_state = market.get("session_state") or (quote.get("market_state") if quote else "") or "unknown"
        instrument_meta = market.get("instrument") or {}
        tz_name = market.get("exchange_timezone") or instrument_meta.get("exchange_timezone") or "Asia/Kolkata"
        market_zone = ZoneInfo(tz_name)
        price_unit = "points" if symbol.startswith("^") else (market["currency"] or "")
        display_name = instrument_meta.get("name") or instrument_meta.get("display_name") or market.get("name") or symbol
        summary = Text(f"{display_name} ({symbol})  ·  {status}  /  Session: {session_state}  /  Stream {market['stream_status']}\n")
        quote_ts = (quote.get("timestamp") or quote.get("market_time")) if quote else None
        if quote and quote.get("price") is not None:
            ts_label = ""
            if quote_ts:
                ts_str = datetime.fromisoformat(quote_ts).astimezone(market_zone).strftime("%d %b %Y %H:%M:%S %Z")
                ts_label = f"  ·  {ts_str}"
            movement = quote.get("change_percent")
            change = f"  {movement:+.2f}%" if movement is not None else ""
            summary.append(f"{quote['price']:,.2f} {price_unit}{change}{ts_label}\n", style="bold")
        else:
            summary.append("Quote price unavailable.\n", style="dim")
        if quote:
            range_bits = []
            if quote.get("day_low") is not None and quote.get("day_high") is not None:
                range_bits.append(f"Day {quote['day_low']:,.2f}–{quote['day_high']:,.2f}")
            if quote.get("fifty_two_week_low") is not None and quote.get("fifty_two_week_high") is not None:
                range_bits.append(f"52W {quote['fifty_two_week_low']:,.2f}–{quote['fifty_two_week_high']:,.2f}")
            if quote.get("volume") is not None and quote["volume"] > 0:
                range_bits.append(f"Vol {number(quote['volume'])}")
            if range_bits:
                summary.append("  │  ".join(range_bits) + "\n", style="#92a9c3")
        if market.get("warning"):
            summary.append(market["warning"], style="#f5b573")
        self.show("watch-quote", f"{display_name}  /  {symbol}", summary)

        if interval in ("1d", "1wk", "1mo"):
            tail_bars = bars[-60:]
            plot_bars = [
                (datetime.fromisoformat(b.get("timestamp") or b["time"]).astimezone(market_zone).strftime("%d %b"), b)
                for b in tail_bars
            ]
        else:
            latest_day = (
                datetime.fromisoformat(bars[-1].get("timestamp") or bars[-1]["time"]).astimezone(market_zone).date()
                if bars else None
            )
            plot_bars = [
                (moment.strftime("%H:%M"), bar) for bar in bars
                if (moment := datetime.fromisoformat(bar.get("timestamp") or bar["time"]).astimezone(market_zone)).date() == latest_day
            ]
        categories = [moment for moment, _ in plot_bars]
        price = self.query_one("#watch-price", Chart)
        price.border_title = f"{symbol}  /  {interval} closes"
        price.draw(categories, {"Close": [bar["close"] for _, bar in plot_bars]}, price_unit)
        vol_values = [bar.get("volume") for _, bar in plot_bars]
        volume = self.query_one("#watch-volume", Chart)
        volume.border_title = f"{symbol}  /  {interval} volume"
        if any(v is not None and v > 0 for v in vol_values):
            volume.draw(categories, {"Volume": vol_values}, "shares", bars=True)
        else:
            volume.draw([], {}, "")

        # Technical indicators & returns pane
        if ind_data and isinstance(ind_data, dict):
            li = ind_data.get("latest_indicators") or {}
            vol_meta = ind_data.get("volatility") or {}
            liq_meta = ind_data.get("volume_analytics") or {}
            ind_txt = Text()
            ind_txt.append(
                f"SMA-20 {number(li.get('sma_20'))}  │  SMA-50 {number(li.get('sma_50'))}  │  "
                f"RSI-14 {number(li.get('rsi_14'))}  │  MACD {number(li.get('macd_line'))} (Sig {number(li.get('macd_signal'))})\n"
            )
            ind_txt.append(
                f"20d Ann Vol {number(vol_meta.get('realized_volatility_20_ann_pct'))}%  │  "
                f"Max DD {number(vol_meta.get('max_drawdown_pct'))}%  │  "
                f"Candle VWAP (approx) {number(liq_meta.get('candle_vwap_approx'))}",
                style="#92a9c3",
            )
            self.show("watch-indicators", f"Indicators ({interval}, n={ind_data.get('bar_count', 0)})", ind_txt)
        else:
            asum = market.get("analytics_summary") or {}
            self.show(
                "watch-indicators",
                "Technical indicators",
                f"SMA-20 {number(asum.get('sma_20'))}  │  RSI-14 {number(asum.get('rsi_14'))}  │  MACD Hist {number(asum.get('macd_histogram'))}",
            )

        # Benchmark comparison & storage status pane
        cmp_txt = Text()
        if cmp_data and cmp_data.get("assets"):
            asset = next((a for a in cmp_data["assets"] if a["symbol"] == symbol), cmp_data["assets"][0])
            cmp_txt.append(
                f"vs {cmp_data.get('benchmark_symbol', '^NSEI')}: Ret {number(asset.get('period_return_pct'))}%  │  "
                f"Excess {number(asset.get('excess_return_vs_benchmark_pct'))}%  │  "
                f"Corr {number(asset.get('correlation_vs_benchmark'))}  │  Beta {number(asset.get('beta_vs_benchmark'))}\n"
            )
        if status_data:
            cnts = status_data.get("counts") or {}
            st_meta = status_data.get("stream") or {}
            cmp_txt.append(
                f"Storage ({status_data.get('db_name', 'market_intelligence.duckdb')}): "
                f"candles={cnts.get('candles', 0)} quotes={cnts.get('quotes', 0)}  │  Stream state={st_meta.get('state', 'idle')}",
                style="#92a9c3",
            )
        self.show("watch-compare", "Benchmark & storage diagnostics", cmp_txt or "Local snapshot active.")

        if inst_data and inst_data.get("items"):
            if not self.watch_instruments:
                self.watch_instruments = list(inst_data["items"])
                self.choices(
                    "watch-symbol",
                    [(f"{r['display_name']} ({r['symbol']})", r["symbol"]) for r in self.watch_instruments],
                    symbol,
                )
            self.grid(
                "watch-table",
                f"Verified market universe ({inst_data['total']} instruments — click row to inspect)",
                ("Symbol", "Name", "Group", "Cur", "Price", "Chg%", "Freshness", "Session"),
                (
                    (
                        r["symbol"],
                        r["display_name"],
                        label(r["group"]),
                        r["currency"],
                        r["latest_price"],
                        f"{r['latest_change_pct']:+.2f}%" if r.get("latest_change_pct") is not None else "—",
                        label(r["freshness_state"]),
                        label((r.get("session") or {}).get("state", "")),
                    )
                    for r in inst_data["items"]
                ),
                keys=[r["symbol"] for r in inst_data["items"]],
            )

        self.set_status(f"Market Watch  /  {symbol}  /  {status}")

    @work(exclusive=True, group="view")
    async def load_view(self) -> None:
        selected = self.selection
        if selected is None:
            return
        active = self.query_one("#workspaces", TabbedContent).active
        if active == "watch":
            return
        views = {
            "markets": self.load_markets, "peers": self.load_peers, "filings": self.load_filings,
            "analyst": self.load_analyst, "reports": self.load_reports, "quality": self.load_quality,
            "evaluation": self.load_evaluation, "corporate": self.load_corporate, "regulatory": self.load_regulatory,
            "operations": self.load_operations,
        }
        view = self.query_one(f"#{active}", TabPane)
        self.set_status(f"Loading {active} · {selected.industry} · {selected.period}…")
        view.loading = True
        try:
            await views[active](selected)
        except RequestFailed as exc:
            view.query_one(VerticalScroll).display = False
            self.set_status(str(exc), error=True)
        else:
            view.query_one(VerticalScroll).display = True
            self.set_status(f"{label(selected.industry)}  /  {selected.period}  /  "
                            f"{SCOPE_LABELS.get(selected.scope, label(selected.scope))}")
        finally:
            view.loading = False

    def metric_name(self, metric: str) -> str:
        return next((m["metric_name"] for m in self.metrics if m["metric_id"] == metric), metric)

    def up_to(self, period: str) -> list[str]:
        return [p["period_id"] for p in self.periods if p["period_id"] <= period]

    async def load_markets(self, selected: Selection) -> None:
        endpoint = "analytics/banking/overview" if selected.industry == "banking" else "analytics/market-overview"
        series, rank, overview = await asyncio.gather(
            self.request("analytics/timeseries", {**selected.analytics, "metric_id": selected.metric}),
            self.request("analytics/benchmarks", selected.benchmark),
            self.request(endpoint, {**selected.analytics, "period_id": selected.period}),
        )
        periods = self.up_to(selected.period)
        metric = self.metric_name(selected.metric)
        trend = self.query_one("#metric-trend", Chart)
        trend.border_title = f"{metric}  /  history"
        trend.draw([p.replace("-", " ") for p in periods],
                   comparable_trends(series["growth_series"], periods, self.companies), unit(series["unit"]))
        bars = self.query_one("#quarter-bars", Chart)
        bars.border_title = f"Peer comparison  /  {selected.period}"
        rankings = [r for r in rank["rankings"] if numeric(r.get("value"))]
        bars.draw([r["company_id"].upper() for r in rankings],
                  {metric: [r["value"] for r in rankings]}, unit(rank["unit"]), bars=True)

        kpis = overview["headline_kpis"]
        out = Text(kpis["covered_market_label"] + "\n", style="dim")
        primary = (
            ("Deposits", "deposits_aggregate", "aggregate_sum"),
            ("Advances", "advances_aggregate", "aggregate_sum"),
            ("Net interest income", "nii_aggregate", "aggregate_sum"),
            ("Weighted NIM", "nim_weighted", "weighted_mean"),
        ) if selected.industry == "banking" else (
            ("Revenue", "revenue_aggregate", "aggregate_sum"),
            ("Subscribers", "subscribers_aggregate", "aggregate_sum"),
            ("EBITDA", "ebitda_aggregate", "aggregate_sum"),
            ("Wtd. EBITDA margin", "ebitda_margin_weighted", "weighted_mean"),
        )
        for index, (title, key, stat) in enumerate(primary):
            field = kpis[key]
            if index:
                out.append("  │  ", style="dim")
            out.append(f"{title}  ", style="#92a9c3")
            out.append(value_with_unit(field.get(stat), field["unit"]), style="bold")
        self.show("market-kpis", "Coverage & key figures", out)

        notes = Text()
        sector = overview.get("latest_sector_context")
        if sector and sector["period_id"] == selected.period:
            section(notes, "RBI banking sector context")
            notes.append(f"Covered banks account for {value_with_unit(sector['covered_share_of_scb_deposits_pct'], 'PERCENT')} "
                         f"of reported SCB deposits and {value_with_unit(sector['covered_share_of_scb_credit_pct'], 'PERCENT')} of credit.")
        hhi = (overview.get("trai_market_share") or {}).get("latest_valid_hhi")
        if hhi:
            section(notes, "TRAI market concentration")
            notes.append(f"{hhi['period']}  ·  HHI "
                         f"{number(hhi.get('hhi_lower_bound'))} – {number(hhi.get('hhi_upper_bound'))}")
        if overview["top_insights"]:
            section(notes, "Research insights")
            for item in overview["top_insights"]:
                notes.append(f"• {item['headline']}\n")
        warnings = [d["message"] for d in overview["diagnostics"] if d["severity"] in ("warning", "error")]
        warnings.extend(d["message"] for d in rank["diagnostics"] if d["severity"] in ("warning", "error"))
        if warnings:
            section(notes, "Comparability and coverage")
            notes.append("\n".join(dict.fromkeys(warnings)), style="#f5b573")
        self.show("market-notes", "Market intelligence", notes or Text("No additional insights for this selection."))

    async def load_peers(self, selected: Selection) -> None:
        benchmark, history = await asyncio.gather(
            self.request("analytics/benchmarks", selected.benchmark),
            self.request("analytics/timeseries", {**selected.analytics, "metric_id": selected.metric}),
        )
        ranked = benchmark["rankings"]
        metric = self.metric_name(selected.metric)
        self.grid("peer-table", f"{metric} · {selected.period} · highest value first",
                  ("Rank", "Company", "Value", "vs. peer mean", "Scope"),
                  ((r["rank"], r["company_name"], value_with_unit(r["value"], r["unit"]),
                    number(r["delta_vs_peer_mean"]), label(r["reporting_scope"])) for r in ranked),
                  keys=[r["company_id"] for r in ranked])
        periods = self.up_to(selected.period)
        series = comparable_trends(history["growth_series"], periods, self.companies)
        self.grid("history-table", f"Historical values · {unit(history['unit'])}", ("Company", *periods),
                  ([company, *values] for company, values in series.items()))
        notes = [d["message"] for d in benchmark["diagnostics"]]
        self.show("peer-source", "Peer methodology & source evidence",
                  "\n".join([benchmark["formula"], *notes]) if ranked or notes else "No verified peers for this selection.")

    @on(DataTable.RowSelected, "#peer-table")
    def peer_row(self, event: DataTable.RowSelected) -> None:
        if self.selection and event.row_key.value:
            self.load_peer_evidence(self.selection, event.row_key.value)

    @work(exclusive=True, group="research")
    async def load_peer_evidence(self, selected: Selection, company: str) -> None:
        try:
            data = await self.request("evidence/observations", {
                **selected.benchmark, "company_id": company, "validation_status": "valid", "limit": 10,
            })
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        out = Text()
        for item in data["items"]:
            section(out, f"{item['company_name']}  ·  {item['period_id']}")
            out.append(value_with_unit(item["canonical_value"], item["canonical_unit"]) + "\n")
            link(out, item)
            if item.get("evidence_snippet"):
                out.append("\n" + item["evidence_snippet"])
        self.show("peer-source", "Observation provenance", out or Text("No source evidence returned."))

    async def load_filings(self, selected: Selection) -> None:
        if self.results_for.get("filings") == selected:
            return
        self.results_for.pop("filings", None)
        data = await self.request("evidence/sources", {"industry_id": selected.industry, "period_id": selected.period})
        self.source_rows = data["items"]
        self.grid("sources-table", f"Source register · {selected.period}",
                  ("Publisher", "Filing", "Type", "Published"),
                  ((r["publisher"], r["title"], label(r["source_type"]), r["publication_date"])
                   for r in self.source_rows),
                  keys=[str(i) for i in range(len(self.source_rows))])
        self.show("source-detail", "Source evidence", "Select a filing to see its source link and metadata."
                  if self.source_rows else "No filings were recorded for this selection.")

    @on(DataTable.RowSelected, "#sources-table")
    def filing_row(self, event: DataTable.RowSelected) -> None:
        row = self.source_rows[int(event.row_key.value)]
        out = Text()
        link(out, row)
        details = [row.get("publisher"), row.get("reporting_period") or row.get("period_id"), row.get("publication_date")]
        out.append("\n" + "  ·  ".join(str(value) for value in details if value), style="dim")
        if row.get("sha256_checksum"):
            out.append("\nSHA-256  " + row["sha256_checksum"])
        excerpt = row.get("excerpt") or row.get("notes")
        if excerpt:
            out.append("\n\n" + excerpt)
        self.show("source-detail", "Source evidence", out)

    @on(Button.Pressed, "#browse-filings")
    def browse(self) -> None:
        self.workers.cancel_group(self, "research")
        self.results_for.pop("filings", None)
        self.load_view()

    @on(Input.Submitted, "#filing-query")
    @on(Button.Pressed, "#search-filings")
    def submit_search(self) -> None:
        query = self.query_one("#filing-query", Input).value.strip()
        if query and self.selection:
            self.search(self.selection, query)

    @work(exclusive=True, group="research")
    async def search(self, selected: Selection, query: str) -> None:
        self.set_status("Searching indexed filings…")
        try:
            data = await self.request("rag/search", body={
                "industry_id": selected.industry, "query": query, "period_ids": [selected.period],
                "mode": "auto", "top_k": 12,
            })
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        self.source_rows = data["evidence"]
        self.results_for["filings"] = selected
        self.grid("sources-table", f"Filing search · {data['retrieval_mode']} · {selected.period}",
                  ("Publisher", "Filing", "Pages", "Period"),
                  ((r["publisher"], r["title"], r["page_range_label"], r["reporting_period"])
                   for r in self.source_rows), keys=[str(i) for i in range(len(self.source_rows))])
        self.show("source-detail", "Retrieved evidence", data["insufficiency_reason"] or
                  ("Select a passage to read it and open the original filing." if self.source_rows else "No matches."))
        self.set_status(f"{len(self.source_rows)} filing passages found.")

    async def load_analyst(self, selected: Selection) -> None:
        if self.results_for.get("analyst") == selected:
            return
        self.results_for.pop("analyst", None)
        data = await self.request("analyst/status")
        mode = data["active_provider"] if data["llm_enabled"] else "Deterministic analysis"
        self.show("analyst-answer", "AI Analyst", f"{mode}  ·  {selected.industry}  ·  {selected.period}\n"
                  "Ask a financial question. Results, methodology and citations appear here.")
        self.query_one("#analyst-chart", Chart).display = False
        self.query_one("#analyst-data", DataTable).display = False

    @on(Input.Submitted, "#question")
    @on(Button.Pressed, "#ask")
    def submit_question(self) -> None:
        question = self.query_one("#question", Input).value.strip()
        if question and self.selection:
            self.ask(self.selection, question)

    @work(exclusive=True, group="research")
    async def ask(self, selected: Selection, question: str) -> None:
        self.set_status("Running the analyst…")
        try:
            data = await self.request("analyst/ask", body={
                "question": question, "industry_id": selected.industry, "preferred_period_id": selected.period,
                "preferred_scope_group": selected.scope,
            })
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        out = Text(data["interpretation"])
        for kind, lines in (data.get("answer_sections") or {}).items():
            if lines:
                section(out, label(kind))
                out.append("\n".join(f"• {line}" for line in lines))
        if data["methodology"]:
            section(out, "Methodology")
            out.append(data["methodology"])
        for item in data["clarification_options"]:
            out.append("\n• " + (item.get("label") or item.get("description") or str(item)))
        if data["diagnostics"]:
            section(out, "Diagnostics")
            out.append("\n".join(d["message"] for d in data["diagnostics"]))
        if data["sources"]:
            section(out, "Citations")
            for item in data["sources"]:
                link(out, item)
                out.append("\n")
        self.show("analyst-answer", f"Analyst · {label(data['status'])}", out)
        terms = data.get("chart")
        chart = self.query_one("#analyst-chart", Chart)
        chart.display = bool(terms)
        if terms:
            chart.border_title = terms["title"]
            series = {}
            for item in terms["series"]:
                values = {point["period"]: point["value"] for point in item["points"]}
                series[item["label"]] = [values.get(period) for period in terms["periods"]]
            chart.draw(terms["periods"], series, unit(terms["unit"]), bars=terms["chart_type"] == "bar")
        rows = self.query_one("#analyst-data", DataTable)
        rows.display = bool(data["results"])
        if rows.display:
            heads = data["columns"]
            self.grid("analyst-data", f"Query results · {data['row_count']} rows", tuple(heads),
                      ([row.get(col) for col in heads] for row in data["results"]))
        self.results_for["analyst"] = selected
        self.set_status(f"Analyst · {label(data['status'])} · {number(data['execution_ms'])} ms")

    async def load_reports(self, selected: Selection) -> None:
        config, artifacts = await asyncio.gather(
            self.request("reports/config", {"industry_id": selected.industry}),
            self.request("reports/artifacts", {"industry_id": selected.industry}),
        )
        self.templates = {item["report_type"]: item for item in config["templates"]}
        self.choices("report-template", [(t["title"], key) for key, t in self.templates.items()],
                     self.select("report-template"))
        saved = artifacts["items"]
        self.grid("report-list", "Saved briefings · select to open", ("Report", "Quarter", "Review", "Sources"),
                  ((r["report_title"], r["reporting_period"], label(r["review_state"]), r["sources_count"])
                   for r in saved), keys=[r["report_id"] for r in saved])
        if self.results_for.get("reports") != selected:
            self.results_for.pop("reports", None)
            self.query_one("#report-figures", Vertical).display = False
            self.show("report-content", "Research briefings", "Open a saved briefing or generate one for the selected quarter.")

    @on(DataTable.RowSelected, "#report-list")
    def saved_report(self, event: DataTable.RowSelected) -> None:
        selected = self.selection
        if selected and event.row_key.value:
            self.open_report(selected, event.row_key.value)

    @work(exclusive=True, group="research")
    async def open_report(self, selected: Selection, report_id: str) -> None:
        self.set_status("Opening saved briefing…")
        try:
            report = await self.request(f"reports/artifacts/{report_id}")
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        self.show_report(selected, report)

    @on(Button.Pressed, "#generate-report")
    def submit_report(self) -> None:
        template = self.templates.get(self.select("report-template"))
        if template and self.selection:
            self.generate_report(self.selection, template)

    @work(exclusive=True, group="research")
    async def generate_report(self, selected: Selection, template: dict) -> None:
        self.set_status("Generating and validating a research briefing…")
        try:
            periods = self.up_to(selected.period)
            report = await self.request("reports/generate", body={
                "config": {
                    "industry_id": selected.industry, "report_type": template["report_type"],
                    "company_ids": template["default_companies"], "reporting_period": selected.period,
                    "comparison_period": periods[-2] if len(periods) > 1 else None,
                    "reporting_scope": template["default_scope_group"], "research_depth": "standard",
                    "synthesis_mode": "deterministic",
                },
                "save_artifact": False,
            })
        except RequestFailed as exc:
            self.set_status(str(exc), error=True)
            return
        self.show_report(selected, report)

    def show_report(self, selected: Selection, report: dict) -> None:
        config = report["config"]
        check = report["validation"]
        out = Text(f"{config['reporting_period']}  ·  {label(config['reporting_scope'])}  ·  "
                   f"{label(check['review_state'])}\n\n", style="#92a9c3")
        out.append(report["executive_summary_text"])
        for chapter in report["sections"]:
            section(out, chapter["title"])
            out.append(chapter["summary"])
            for group in ("observed_facts", "management_commentary", "analytical_interpretation"):
                for claim in chapter[group]:
                    out.append("\n• " + claim["statement"])
            for limit in chapter["limitations"]:
                out.append("\n• " + limit, style="#f5b573")
        if check["findings"]:
            section(out, "Validation findings")
            out.append("\n".join(f"• {finding['message']}" for finding in check["findings"]))
        if report["source_references"]:
            section(out, "Source registry")
            for record in report["source_references"]:
                link(out, record)
                out.append("\n")
        self.report_figures = {
            chart["chart_id"]: chart for chapter in report["sections"] for chart in chapter["charts"]
            if chart["categories"] and chart["series"]
        }
        self.choices("report-figure", [(fig["title"], key) for key, fig in self.report_figures.items()])
        self.query_one("#report-figures", Vertical).display = bool(self.report_figures)
        self.draw_report_figure()
        self.show("report-content", report["report_title"], out)
        self.results_for["reports"] = selected
        self.set_status(f"{label(check['review_state'])} · {check['verified_claims_count']} verified claims · "
                        f"{len(report['source_references'])} sources")

    @on(Select.Changed, "#report-figure")
    def draw_report_figure(self) -> None:
        figure = self.report_figures.get(self.select("report-figure"))
        if not figure:
            return
        series = {}
        for item in figure["series"]:
            if figure["chart_type"] == "hhi_band" and item["secondary_data"]:
                series[f"{item['name']} · lower"] = item["data"]
                series[f"{item['name']} · upper"] = item["secondary_data"]
            else:
                series[item["name"]] = item["data"]
        chart = self.query_one("#report-chart", Chart)
        chart.border_title = figure["title"]
        chart.draw(figure["categories"], series, unit(figure["unit"]),
                   bars=figure["chart_type"] not in ("line", "hhi_band"))

    async def load_quality(self, selected: Selection) -> None:
        data = await self.request("quality/overview", {"industry_id": selected.industry})
        counts = data["counts"]
        coverage = [(label(item["value_state"]), item["count"]) for item in data["value_state_breakdown"]]
        self.show("coverage", f"{label(selected.industry)} coverage · {counts['coverage_cells_total']} matrix cells",
                  block_bars(coverage, scale=max((count for _, count in coverage), default=1)))
        gaps = [r for r in data["coverage_matrix"] if (
            r["period_id"] == selected.period and r["scope_group"] == selected.scope
            and r["coverage_status"] != "valid"
        )]
        self.grid("gap-table", f"Coverage gaps · {selected.period} · {len(gaps)} cells",
                  ("Company", "Metric", "Status", "Reason"),
                  ((r["company_name"], r["metric_name"], label(r["coverage_status"]),
                    r["review_reasons"] or label(r["null_reason_type"] or "")) for r in gaps))
        out = Text(f"{counts['source_provenance_count']} sources · {counts['validation_errors']} errors · "
                   f"{counts['validation_warnings']} warnings")
        if data["validation_issues"]:
            section(out, "Validation findings")
            for item in data["validation_issues"]:
                out.append(f"• {label(item['severity'])}  {item['message']}\n")
        self.show("quality-notes", "Warehouse checks", out)

    async def load_evaluation(self, selected: Selection) -> None:
        params = {"industry_id": selected.industry}
        latest, cases = await asyncio.gather(
            self.request("evaluation/latest", params),
            self.request("evaluation/cases", {**params, "limit": 25}),
        )
        runs = latest["runs"]
        self.show("score-chart", f"{label(selected.industry)} evaluation · overall pass rate",
                  block_bars([(r["system_label"], r["overall_pass_rate"]) for r in runs], scale=1, percent=True)
                  if runs else latest["message"] or "No saved evaluation run.")
        self.grid("score-table", f"Benchmark runs · {latest['total_benchmark_cases']} cases",
                  ("System", "Cases", "Held-out", "Numeric", "Security"),
                  ((r["system_label"], r["total_cases"], percent(r["heldout_pass_rate"]),
                    percent(r["numerical_correctness"]) if r["numerical_applicable"] else "—",
                    percent(r["security_pass_rate"]) if r["security_applicable"] else "—") for r in runs))
        self.grid("case-table", f"Evaluation cases · showing {len(cases['items'])} of {cases['total']}",
                  ("Case", "System", "Result", "Question"),
                  ((r.get("case_id"), r.get("system_id"), "Pass" if r.get("passed") else "Fail",
                    r.get("question")) for r in cases["items"]))

    @on(Select.Changed, "#corp-entity, #corp-section")
    @on(Button.Pressed, "#corp-go")
    @on(Input.Submitted, "#corp-query")
    def corporate_filter_changed(self) -> None:
        if self.query_one("#workspaces", TabbedContent).active == "corporate":
            self.load_view()

    @on(DataTable.RowSelected, "#corp-table")
    def corporate_row_selected(self, event: DataTable.RowSelected) -> None:
        key = event.row_key.value
        if key and str(key).startswith("ev_"):
            self.open_corporate_event(str(key))

    @work(exclusive=True, group="research")
    async def open_corporate_event(self, event_id: str) -> None:
        try:
            detail = await self.request(f"corporate/events/{event_id}")
        except RequestFailed as exc:
            self.show("corp-detail", "Event Detail", str(exc))
            return
        ev = detail["event"]
        out = Text(f"{ev['canonical_title']}\n", style="bold")
        out.append(f"{ev['entity_id'].upper()}  ·  {ev['primary_category']}  ·  {ev['materiality']}  ·  {ev['publication_timestamp_exchange']}\n", style="#92a9c3")
        for s in detail.get("sources", [])[:5]:
            out.append(f"\n• [{s['provider']}] {s['original_title']} ({s['publication_timestamp_exchange']})")
        rx = detail.get("market_reaction")
        if rx and rx.get("data_available"):
            out.append(f"\n\nMarket reaction: T0={rx.get('t0_return_pct')}%  T+5={rx.get('t5_return_pct')}%  Excess={rx.get('excess_t5_return_pct')}%")
        self.show("corp-detail", "Selected Event & Sources", out)

    async def load_corporate(self, _selected: Selection) -> None:
        ent_val = self.select("corp-entity")
        sec_val = self.select("corp-section")
        entity_id = None if not isinstance(ent_val, str) or ent_val == "all" else ent_val
        sec = sec_val if isinstance(sec_val, str) else "feed"
        query_txt = self.query_one("#corp-query", Input).value.strip()

        if sec == "feed":
            params: dict[str, Any] = {"limit": 30}
            if entity_id:
                params["entity_id"] = entity_id
            if query_txt:
                params["search"] = query_txt
            data = await self.request("corporate/events", params)
            items = data.get("items", [])
            self.show("corp-summary", f"Corporate Disclosures ({data.get('total', 0)} canonical events)",
                      f"Entity: {entity_id or 'All'}  ·  Deduplicated multi-provider timeline. Select any row below for source links.")
            self.grid("corp-table", "Canonical Events",
                      ("Date", "Entity", "Category", "Materiality", "Headline", "Src"),
                      ((e.get("event_date") or e["publication_timestamp_utc"][:10], e["entity_id"].upper(),
                        e["primary_category"], e["materiality"], e["canonical_title"][:72], e["source_count"]) for e in items),
                      keys=[e["event_id"] for e in items])
            self.show("corp-detail", "Event Detail", "Select a row to view linked source filings and market reactions.")
            return

        target_ent = entity_id or "hdfc"
        if sec == "actions":
            ana = await self.request(f"corporate/actions/{target_ent}/analytics")
            divs = ana.get("dividend_timeline", [])
            sb = ana.get("splits_and_bonuses", [])
            self.show("corp-summary", f"{target_ent.upper()} · Corporate Actions & Yield",
                      f"Dividends: {ana.get('dividend_count')}  ·  Trailing 12M DPS: {ana.get('trailing_12m_dps')} {ana.get('dividend_currency') or ''}  ·  Freq: {ana.get('dividend_frequency')}  ·  Trailing Yield: {ana.get('trailing_dividend_yield_pct')}%")
            self.grid("corp-table", "Dividend Timeline",
                      ("Ex-Date", "Type", "Amount", "Provider", "Status", "Description"),
                      ((d.get("ex_date") or "—", d["action_type"], d["dividend_amount"], d["provider"], d["validation_status"], d["description"][:60]) for d in divs))
            detail_lines = "\n".join(f"• {s.get('ex_date')}: {s.get('description')}" for s in sb) or "No splits or bonus issues recorded."
            self.show("corp-detail", "Splits & Bonuses", f"{detail_lines}\n\n{ana.get('yield_note', '')}")
            return

        if sec == "earnings":
            cal, rel = await asyncio.gather(
                self.request("corporate/earnings-calendar", {"entity_id": target_ent, "limit": 25}),
                self.request("corporate/earnings-releases", {"entity_id": target_ent, "limit": 20}),
            )
            self.show("corp-summary", f"{target_ent.upper()} · Calendar ({cal.get('total')}) & Releases ({rel.get('total')})",
                      cal.get("methodology_note", ""))
            self.grid("corp-table", "Earnings Calendar",
                      ("Date", "Type", "Status", "Source", "Title"),
                      ((c["scheduled_date"], c["event_type"], c["effective_status"], c["announcement_source"], c["title"][:68]) for c in cal.get("items", [])))
            rel_txt = "\n".join(f"• {r['calendar_period']} ({r['reporting_scope']}, {r['audit_status']}) announced {r.get('announcement_date')}" for r in rel.get("items", [])[:10])
            self.show("corp-detail", "Standalone vs Consolidated Releases", rel_txt or "No quarterly releases logged.")
            return

        if sec == "reactions":
            rx = await self.request(f"corporate/market-reactions/{target_ent}", {"limit": 20})
            self.show("corp-summary", f"{rx.get('display_name')} ({rx.get('market_symbol')}) · Benchmark {rx.get('benchmark_symbol')}",
                      rx.get("attribution_note", ""))
            self.grid("corp-table", "Event-Window Market Reactions",
                      ("Session", "Category", "T0%", "T+1%", "T+5%", "Ex T+5%", "VolX", "Event"),
                      ((r["effective_session_date"], r["primary_category"],
                        r.get("t0_return_pct") if r.get("t0_return_pct") is not None else "—",
                        r.get("t1_return_pct") if r.get("t1_return_pct") is not None else "—",
                        r.get("t5_return_pct") if r.get("t5_return_pct") is not None else "—",
                        r.get("excess_t5_return_pct") if r.get("excess_t5_return_pct") is not None else "—",
                        r.get("relative_volume_t0") if r.get("relative_volume_t0") is not None else "—",
                        r["canonical_title"][:48]) for r in rx.get("reactions", [])))
            self.show("corp-detail", "Event-Study Note", rx.get("attribution_note", ""))
            return

        if sec == "documents":
            if query_txt:
                res = await self.request("corporate/documents/search", {"q": query_txt, "entity_id": entity_id, "top_k": 10})
                cits = res.get("citations", [])
                self.show("corp-summary", f"Corporate Document RAG Search ({len(cits)} matches)", f"Query: {query_txt}")
                self.grid("corp-table", "Matching Citations",
                          ("Citation", "Index", "Entity", "Score", "Title"),
                          ((c["citation_id"], c["source_index"], c["entity_id"], c["score"], c["title"][:60]) for c in cits))
                self.show("corp-detail", "Top Excerpts", "\n\n".join(f"[{c['citation_id']}] {c['title']}: {c['excerpt'][:240]}" for c in cits[:3]) or "No matches.")
            else:
                docs = await self.request("corporate/documents", {"entity_id": entity_id, "limit": 25})
                items = docs.get("items", [])
                self.show("corp-summary", f"Corporate Document Repository ({docs.get('total', 0)} docs)", "Enter a query above and click Go to search RAG chunks.")
                self.grid("corp-table", "Discovered / Indexed Documents",
                          ("Date", "Fmt", "Type", "Status", "Chunks", "Title"),
                          ((d.get("publication_date") or "—", d["file_format"], d["document_type"], d["lifecycle_status"], d["chunk_count"], d["title"][:56]) for d in items))
                self.show("corp-detail", "Document Hint", "PDFs preserve page numbers; XML/XBRL/HTML preserve section provenance.")
            return

        st = await self.request("corporate/providers/status", {"live_probe": "false"})
        cov = st.get("coverage", {})
        c = cov.get("counts", {})
        self.show("corp-summary", "Corporate Providers & Coverage",
                  f"Entities={c.get('entities')}  Announcements={c.get('announcements')}  Events={c.get('events')}  Duplicates={c.get('duplicates_reconciled')}  Actions={c.get('corporate_actions')}  Docs={c.get('documents_indexed')}/{c.get('documents_total')}")
        self.grid("corp-table", "Provider Health Matrix",
                  ("Provider", "Status", "HTTP", "Message"),
                  ((p["provider_id"], p["status"], p.get("http_status") or "—", p["message"][:72]) for p in st.get("providers", [])))
        self.show("corp-detail", "Entity Counts", "\n".join(f"• {r['display_name']}: {r['announcements']} ann, {r['events']} ev, {r['actions']} act" for r in cov.get("by_entity", [])))

    @on(Select.Changed, "#reg-section")
    @on(Button.Pressed, "#reg-go")
    @on(Input.Submitted, "#reg-query")
    def regulatory_filter_changed(self) -> None:
        if self.query_one("#workspaces", TabbedContent).active == "regulatory":
            self.load_view()

    async def load_regulatory(self, _selected: Selection) -> None:
        sec_val = self.select("reg-section")
        sec = sec_val if isinstance(sec_val, str) else "fx"
        q = self.query_one("#reg-query", Input).value.strip()

        if sec == "fx":
            fx = await self.request("macro/fx")
            lat = fx.get("latest") or {}
            self.show("reg-summary", fx.get("display_name") or "FX Reference Rate",
                      f"Latest={lat.get('rate')} ({lat.get('date')})  │  1D={lat.get('daily_change_pct')}%  1M={lat.get('monthly_change_pct')}%  YTD={lat.get('ytd_change_pct')}%  AnnVol={lat.get('annualized_volatility_pct')}%")
            self.grid("reg-table", "Recent Official FX Sessions",
                      ("Date", "Rate", "Unit"),
                      ((r["date"], r["value"], fx.get("canonical_unit")) for r in (fx.get("series") or [])[-30:][::-1]))
            self.show("reg-detail", "Convention & Attribution", f"{fx.get('source_attribution', '')}\n{fx.get('direction_note', '')}")
            return

        if sec == "policy":
            pol = await self.request("macro/policy")
            cor = pol.get("corridor") or {}
            self.show("reg-summary", "RBI Monetary Policy Corridor",
                      f"Repo={cor.get('repo_rate')}%  │  SDF={cor.get('sdf_floor_rate')}%  │  MSF={cor.get('msf_ceiling_rate')}%  │  Width={cor.get('corridor_width_bps')} bps")
            self.grid("reg-table", "MPC Resolutions & Policy Events",
                      ("Effective", "Type", "Bps", "Title"),
                      ((e["effective_date"], e["event_type"], e.get("change_bps") if e.get("change_bps") is not None else "—", e["title"][:68]) for e in (pol.get("events") or [])[:25]))
            self.show("reg-detail", "Bank NIM Comparability", pol.get("comparability_note", ""))
            return

        if sec == "liquidity":
            liq = await self.request("macro/liquidity")
            hl = liq.get("headline_liquidity") or {}
            sp = liq.get("money_market_spreads") or {}
            self.show("reg-summary", "System Liquidity & Overnight Rates",
                      f"Net Liq={hl.get('latest_net_liquidity_cr')} Cr ({hl.get('regime_label')})  │  WACR={sp.get('wacr_pct')}% ({sp.get('wacr_minus_repo_bps')} bps)  TREPS={sp.get('treps_pct')}%")
            self.grid("reg-table", "Daily Net Liquidity (RBI MMO Sec F)",
                      ("Date", "Net Liquidity (INR Cr)"),
                      ((r["date"], r["value"]) for r in (liq.get("series", {}).get("net_liquidity_outstanding") or [])[-30:][::-1]))
            self.show("reg-detail", "Sign Convention", hl.get("sign_convention", ""))
            return

        if sec == "yields":
            ylds = await self.request("macro/yields")
            bm = ylds.get("latest_benchmarks") or {}
            self.show("reg-summary", "SGL G-Sec Yield Curve & T-Bills",
                      f"10Y FBIL Par={(bm.get('gsec_10y_par_yield_fbil') or {}).get('value')}%  │  91D Cutoff={(bm.get('tbill_91d_auction_cutoff') or {}).get('value')}%  │  10Y-91D={bm.get('spread_10y_minus_91d_bps')} bps")
            self.grid("reg-table", "Observed Yield Curve Tenors (No Interpolation)",
                      ("Tenor", "Yield %", "Date", "Scope"),
                      ((p["label"], p.get("yield_pct") if p.get("yield_pct") is not None else "—", p.get("as_of_date") or "—", p["reporting_scope"]) for p in ylds.get("yield_curve_sgl", [])))
            self.show("reg-detail", "Methodology Note", ylds.get("methodology_note", ""))
            return

        if sec == "banking":
            bnk = await self.request("banking/system")
            lat = bnk.get("latest") or {}
            self.show("reg-summary", "Scheduled Commercial Bank System",
                      f"Deposits=₹{(lat.get('scb_aggregate_deposits') or {}).get('value')} Cr  │  Credit=₹{(lat.get('scb_bank_credit') or {}).get('value')} Cr  │  CD={(lat.get('scb_cd_ratio') or {}).get('value')}%")
            self.grid("reg-table", "Covered Peer Banks vs SCB System",
                      ("Bank", "Period", "Deposits Cr", "% SCB Dep", "Advances Cr", "CD %"),
                      ((b["company_id"].upper(), b.get("period_id") or "—", b.get("standalone_deposits_cr") or "—", b.get("approx_share_of_scb_deposits_pct") or "—", b.get("standalone_advances_cr") or "—", b.get("standalone_cd_ratio_pct") or "—") for b in bnk.get("covered_banks_vs_system", [])))
            self.show("reg-detail", "Scope Note", (bnk.get("covered_3bank_summary") or {}).get("accounting_compatibility_note", ""))
            return

        if sec == "sectoral":
            sc = await self.request("banking/sectoral-credit")
            self.show("reg-summary", f"Sectoral Credit Deployment ({sc.get('as_of_date')})",
                      f"Non-Food Credit: ₹{sc.get('non_food_credit_cr')} Crore")
            self.grid("reg-table", "Hierarchical Non-Food Sectors",
                      ("Level", "Category", "INR Cr", "Share%", "YoY%"),
                      ((f"L{c['hierarchy_level']}", c["display_name"], c["value_cr"], c.get("share_of_non_food_credit_pct") or "—", c.get("yoy_growth_pct") or "—") for c in sc.get("categories", [])))
            self.show("reg-detail", "Hierarchy Safeguard", sc.get("hierarchy_warning", ""))
            return

        if sec == "telecom":
            tel = await self.request("telecom/regulatory")
            nat = tel.get("national") or {}
            self.show("reg-summary", "TRAI Monthly & QPIR Telecom",
                      f"Wireless={(nat.get('trai_wireless_subs') or {}).get('value')}M  MobileOnly={(nat.get('trai_mobile_only_subs') or {}).get('value')}M  5G-FWA={(nat.get('trai_fwa_5g_subs') or {}).get('value')}M  HHI={(tel.get('market_concentration') or {}).get('hhi_index')}")
            self.grid("reg-table", "Operator Subscribers & VLR",
                      ("Operator", "Period", "Subs (M)", "MoM +M", "Share%", "VLR%", "Status"),
                      ((o["operator_id"].upper(), o["period_id"], o.get("wireless_mobile_subs_mn") or "—", o.get("mom_net_add_mn") or "—", o.get("market_share_pct") or "—", o.get("active_vlr_pct") or "—", o["revision_status"]) for o in tel.get("operators", [])))
            self.show("reg-detail", "Scope & Methodology Breaks", tel.get("scope_guardrail", ""))
            return

        if sec == "documents":
            if q:
                res = await self.request("regulatory/documents/search", {"q": q, "top_k": 8})
                hits = res.get("hits") or []
                self.show("reg-summary", f"Regulatory Doc Search ({len(hits)} hits)", f"Mode: {res.get('mode')}  ·  Query: {q}")
                self.grid("reg-table", "Matching Passages",
                          ("Institution", "Period", "Pg", "Score", "Title"),
                          ((h["institution"], h["period_id"], h.get("page_number") or "—", h["score"], h["title"][:60]) for h in hits))
                self.show("reg-detail", "Evidence Excerpts", "\n\n".join(f"[{h['period_id']}] {h['excerpt'][:220]}" for h in hits[:3]) or "No matches.")
            else:
                docs = await self.request("regulatory/documents", {"limit": 25})
                items = docs.get("items") or []
                self.show("reg-summary", f"Regulatory Document Repository ({docs.get('total', 0)} docs)", "Enter a query above and press Enter/Go to search BM25 regulatory chunks.")
                self.grid("reg-table", "Registered Official Documents",
                          ("PubDate", "Provider", "Type", "Status", "Title"),
                          ((d.get("publication_date") or "—", d["provider"], d["document_type"], d["lifecycle_status"], d["title"][:56]) for d in items))
                self.show("reg-detail", "RAG Isolation", "BM25 index is stored in data/rag/regulatory_index/ separately from corporate/baseline indices.")
            return

        fr = await self.request("regulatory/freshness")
        self.show("reg-summary", "Dataset Freshness & Provider Health", "Publication cadences differ across daily FX, fortnightly WSS, and monthly TRAI reports.")
        self.grid("reg-table", "Cadence Freshness Matrix",
                  ("Category", "Cadence", "Latest", "Obs", "State"),
                  ((f["category"], f["expected_publication_frequency"], f.get("latest_observation_date") or "—", f["observation_count"], f["freshness_state"]) for f in fr.get("freshness", [])))
        self.show("reg-detail", "Provider Limitations", "\n".join(f"• {p['provider_id']} ({p['status']}): {p.get('limitations', '')}" for p in fr.get("provider_health", [])))

    @on(Select.Changed, "#ops-section")
    @on(Button.Pressed, "#ops-go")
    @on(Input.Submitted, "#ops-search")
    def ops_filter_changed(self) -> None:
        if self.query_one("#workspaces", TabbedContent).active == "operations":
            self.load_view()

    @on(Button.Pressed, "#ops-sync")
    def ops_sync_clicked(self) -> None:
        self._trigger_ops_sync()

    @work(exclusive=True, group="research")
    async def _trigger_ops_sync(self) -> None:
        self.set_status("Submitting local incremental sync across providers…")
        try:
            res = await self.request("local/operations/sync", body={"category": "all", "dry_run": False})
            self.set_status(f"Ops sync completed: submitted={res.get('submitted', 0)} executed={len(res.get('executed') or [])}")
            if self.query_one("#workspaces", TabbedContent).active == "operations":
                self.load_view()
        except RequestFailed as exc:
            self.show("ops-detail", "Sync Blocked / Unavailable", str(exc))
            self.set_status(str(exc), error=True)

    async def load_operations(self, _selected: Selection) -> None:
        sec_val = self.select("ops-section")
        sec = sec_val if isinstance(sec_val, str) else "freshness"
        q = self.query_one("#ops-search", Input).value.strip()

        if sec == "search":
            if not q:
                self.show("ops-summary", "Global Unified Search (Ctrl+K)", "Enter a company, symbol, metric, RBI/TRAI series, corporate event, or document keyword above.")
                self.grid("ops-table", "Search Results", ("Domain", "Identifier", "Detail", "Context"), ())
                self.show("ops-detail", "Entity & Scope Disambiguation", "Matches distinguish RIL vs Jio Platforms vs RJIL, SCB vs 3-bank peer group, and TRAI scopes.")
                return
            res = await self.request("search", {"q": q, "limit_per_group": 6})
            rows = []
            r = res.get("results") or {}
            for c in r.get("companies_and_entities", []):
                rows.append(("Entity", str(c.get("id")), str(c.get("name")), str(c.get("industry_id") or c.get("source_domain"))))
            for inst in r.get("instruments", []):
                rows.append(("Instrument", str(inst.get("symbol")), str(inst.get("display_name")), str(inst.get("exchange"))))
            for s in r.get("regulatory_series", []):
                rows.append(("Reg Series", str(s.get("series_id")), str(s.get("display_name"))[:48], str(s.get("institution"))))
            for ev in r.get("corporate_events", []):
                rows.append(("Corp Event", str(ev.get("entity_id")), str(ev.get("title") or "")[:48], str(ev.get("category"))))
            for doc in r.get("documents", []):
                rows.append(("Document", str(doc.get("index_domain")), str(doc.get("title") or "")[:48], f"score={doc.get('score')}"))
            self.show("ops-summary", f"Unified Search ({res.get('total_matches', 0)} matches)", f"Query: {q}")
            self.grid("ops-table", "Cross-Domain Hits", ("Domain", "Identifier", "Detail", "Context"), rows)
            dis = res.get("disambiguations") or []
            self.show("ops-detail", "Disambiguation Notices", "\n".join(f"• {d['topic']}: {d['message']}" for d in dis) or "No scope/entity ambiguity detected.")
            return

        if sec == "review":
            try:
                rq = await self.request("local/operations/review-queue")
                items = rq.get("fundamentals_items") or []
                self.show("ops-summary", "Pending Human Review Queue",
                          f"Total={rq.get('total_pending_review', 0)}  │  Staged Fundamentals={rq.get('fundamentals_staged_pending', 0)}  Corporate={rq.get('corporate_review_count', 0)}  Regulatory={rq.get('regulatory_quarantined_count', 0)}")
                self.grid("ops-table", "Staged Fundamentals Awaiting Review",
                          ("Staged ID", "Company", "Metric", "Period", "Scope", "Value", "Status"),
                          ((str(x.get("staged_id"))[:14], str(x.get("company_id")), str(x.get("metric_id")), str(x.get("period_id")), str(x.get("reporting_scope")), str(x.get("value")), str(x.get("validation_status"))) for x in items))
                self.show("ops-detail", "Approval Workflow", "Use `quantour jobs` or the local Web /operations console to explicitly approve or reject staged items.")
            except RequestFailed as exc:
                self.show("ops-summary", "Review Queue (Local Loopback Only)", str(exc))
                self.grid("ops-table", "Review Queue", ("Item",), ())
                self.show("ops-detail", "Deployment Mode", "Hosted APIs never allow operational mutations.")
            return

        ov = await self.request("operations/overview")
        sch = ov.get("scheduler") or {}
        js = ov.get("jobs_summary") or {}
        st = ov.get("storage") or {}
        self.show(
            "ops-summary",
            f"Data Operations ({ov.get('deployment_mode', 'unknown')} mode)",
            f"Providers={len(ov.get('providers') or [])}  │  Scheduler={'Running' if sch.get('running') else 'Idle'}  │  Jobs={js.get('jobs_total', 0)} (Fail={js.get('failed', 0)})  │  Review={ov.get('pending_review_total', 0)}  │  Storage={st.get('total_mb', 0):.1f} MB",
        )

        if sec == "providers":
            self.grid("ops-table", "17 Unified Acquisition Providers",
                      ("Provider", "Health", "Categories", "Cadence", "Mode"),
                      ((p["provider_id"], (p.get("live_health") or {}).get("status") or p["health_status"], ",".join(p.get("data_categories") or [])[:28], p.get("publication_cadence", ""), "hosted" if p.get("hosted_eligible") else "local") for p in ov.get("providers", [])))
            notes = [f"• {p['provider_id']}: {(p.get('live_health') or {}).get('message') or p.get('status_note') or ''}" for p in ov.get("providers", []) if p.get("status_note") or p.get("live_health")]
            self.show("ops-detail", "Provider Limitations & Notes", "\n".join(notes[:8]) or "All configured providers checked.")
            return

        if sec == "jobs":
            try:
                jb = await self.request("local/operations/jobs", {"limit": 50})
                rows = jb.get("jobs") or []
            except RequestFailed:
                rows = js.get("recent_jobs") or []
            self.grid("ops-table", "Durable Operational Job Queue",
                      ("Job ID", "Type", "Provider", "State", "Tries", "Records"),
                      ((j["job_id"][:14], j["job_type"], j.get("provider_id") or "—", j["state"], f"{j.get('attempt_count', 0)}/{j.get('max_attempts', 0)}", str(sum((j.get("record_counts") or {}).values()))) for j in rows))
            self.show("ops-detail", "Lifecycle Safeguards", "Jobs remain ineligible for completion until persistence and deterministic validation are verified.")
            return

        if sec == "versions":
            vers = ov.get("versions") or {}
            comps = vers.get("components") or {}
            self.grid("ops-table", f"Dataset Manifest ({str(vers.get('aggregate_version', ''))[:16]})",
                      ("Component", "Version", "Path / Index", "Exists"),
                      ((k, str(v.get("version") or "—"), str(v.get("path") or "—"), "yes" if v.get("exists") else "no") for k, v in comps.items()))
            self.show("ops-detail", "Storage Buckets", "\n".join(f"• {b['bucket']}: {b['size_mb']:.2f} MB" for b in st.get("buckets", [])) or "Hidden in public mode.")
            return

        # Default: freshness
        fr = ov.get("freshness") or {}
        self.grid("ops-table", "Source-Cadence-Aware Dataset Freshness",
                  ("Dataset", "Status", "Delay Cause", "Latest Obs", "Age(d)", "Cadence"),
                  ((d.get("display_name", d["dataset_id"]), d.get("freshness_status", ""), d.get("delay_cause", ""), str(d.get("latest_observation") or d.get("latest_publication") or d.get("latest_acquisition") or "—")[:20], str(d.get("age_days") if d.get("age_days") is not None else "—"), str(d.get("expected_observation_cadence") or "")) for d in fr.get("datasets", [])))
        cons = fr.get("provider_constraints") or []
        self.show("ops-detail", "Blocked / Unconfigured Provider Disclosures", "\n".join(f"• {c['provider_id']} ({c['status']}): {c.get('note', '')}" for c in cons) or "No active acquisition blockers recorded.")


def percent(value: float | None) -> str:
    return f"{value:.1%}" if value is not None else "—"


def remote_base(api_url: str) -> str:
    raw = api_url.rstrip("/")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Use the service's HTTP(S) URL, optionally followed by /api/v1.")
    return raw + ("/" if parsed.path.endswith("/api/v1") else "/api/v1/")


def run_terminal(*, api_url: str | None, db_path: Path | None) -> int:
    embedded = None
    if api_url:
        try:
            base_url = remote_base(api_url)
        except ValueError as exc:
            print(exc)
            return 2
        app = QuantourTerminal(httpx.AsyncClient(base_url=base_url, timeout=75), location=urlsplit(base_url).netloc)
    else:
        from quantour.api.config import ApiSettings
        from quantour.api.main import create_app

        override = {"db_path": db_path.expanduser().resolve()} if db_path else {}
        settings = ApiSettings(log_level="ERROR", structured_logs=False, **override)
        if not settings.db_path.is_file():
            print(f"Warehouse missing at {settings.db_path}. Use --db-path or point --api-url at a Quantour API.")
            return 2
        embedded = create_app(settings)
        transport = httpx.ASGITransport(app=embedded, raise_app_exceptions=False)
        base_url = f"http://127.0.0.1{settings.api_prefix}/"
        app = QuantourTerminal(httpx.AsyncClient(transport=transport, base_url=base_url), location="Local")

    async def serve() -> None:
        async with app.api:
            if embedded:
                async with embedded.router.lifespan_context(embedded):
                    await app.run_async()
            else:
                await app.run_async()

    asyncio.run(serve())
    return 0
