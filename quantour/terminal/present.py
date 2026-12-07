"""Charts and formatting shared by the terminal views."""

from __future__ import annotations

from collections import defaultdict
import math

from rich.text import Text
from textual.widgets import DataTable, Static

PALETTE = ("#8bddf3", "#f5c08d", "#8ad7ba", "#c4afee")
UNITS = {
    "INR_CRORE": "₹ crore",
    "INR_PER_USER_MONTH": "₹ / user / month",
    "MILLION_SUBSCRIBERS": "million subscribers",
    "PERCENT": "%",
    "PERCENTAGE_POINTS": "pp",
    "BASIS_POINTS": "bps",
}


def label(value: str) -> str:
    return value.replace("_", " ").capitalize()


def unit(value: str | None) -> str:
    return UNITS.get(value, label(value) if value else "")


def number(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def value_with_unit(value: object, code: str | None) -> str:
    if value is None:
        return "—"
    suffix = unit(code)
    return f"{number(value)}{suffix}" if suffix == "%" else f"{number(value)} {suffix}".strip()


def section(out: Text, heading: str) -> None:
    if out:
        out.append("\n\n")
    out.append(heading + "\n", style="bold #82d9f4")


def link(out: Text, record: dict, *, fallback: str = "") -> None:
    title = record.get("title") or record.get("source_title") or record.get("source_id") or fallback
    if not title:
        return
    url = record.get("document_url") or record.get("landing_page_url") or ""
    out.append(title, style=f"underline link {url}" if url.startswith(("https://", "http://")) else "")
    page = record.get("page_range_label") or record.get("source_page_number") or record.get("page_number")
    if page:
        out.append(f"  ·  p. {page}", style="dim")


def table(widget: DataTable, headers: tuple[str, ...], rows=(), *, keys=None) -> None:
    widget.clear(columns=True)
    widget.add_columns(*headers)
    if keys is None:
        widget.add_rows(tuple(Text(number(item)) for item in row) for row in rows)
        return
    for key, row in zip(keys, rows, strict=True):
        widget.add_row(*(Text(number(item)) for item in row), key=key)


def block_bars(rows: list[tuple[str, float | None]], *, scale: float, percent: bool = False) -> Text:
    out = Text()
    for index, (name, value) in enumerate(rows):
        width = min(20, max(1, round(20 * value / scale))) if value and scale else 0
        color = PALETTE[index % len(PALETTE)]
        out.append(f"{name:<25} ")
        out.append("━" * width, color)
        out.append("─" * (20 - width), "#344b63")
        formatted = f"{value:.1%}" if percent and value is not None else number(value)
        out.append(f"  {formatted}\n")
    return out


def comparable_trends(rows: list[dict], periods: list[str], companies: dict[str, str]):
    """Build separate series for each company and accounting scope with explicit gaps."""
    values = defaultdict(dict)
    for row in rows:
        point = row["value"]
        if row["status"] == "ok" and row["period"] in periods and point is not None:
            key = (row["company_id"], row["reporting_scope"])
            values[key][row["period"]] = point
    counts = defaultdict(int)
    for company, _ in values:
        counts[company] += 1
    series = {}
    for (company, scope), points in sorted(values.items()):
        name = companies.get(company, company)
        if counts[company] > 1:
            name = f"{name} · {label(scope)}"
        series[name] = [points.get(period) for period in periods]
    return series


def panel(widget: Static, title: str, content: Text | str) -> None:
    widget.border_title = title
    widget.update(Text(content) if isinstance(content, str) else content)


def numeric(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)
