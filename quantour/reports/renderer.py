"""Jinja2 rendering, inline SVG chart generation, and multi-format report exports (R9)."""

from __future__ import annotations

import csv
from html import escape
import io
from pathlib import Path
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from quantour.reports.materiality import STATISTICAL_VS_MATERIALITY_NOTE
from quantour.reports.schemas import (
    ReportArtifact,
    ReportArtifactSummary,
    ReportChartSpec,
    ReportTableSpec,
)

_TEMPLATES_DIR = Path(__file__).with_name("templates")
_SAFE_REPORT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,120}$")

_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
_MD_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=False,
    trim_blocks=False,
    lstrip_blocks=False,
    keep_trailing_newline=True,
)


def _format_cell(val: Any, hint: str = "text") -> str:
    if val is None or val == "":
        return "N/A"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, (int, float)):
        if hint == "inr_cr":
            return f"₹{val:,.1f} Cr"
        if hint == "inr":
            return f"₹{val:,.1f}"
        if hint == "pct":
            return f"{val:.2f}%"
        if hint == "pp":
            return f"{val:+.2f} pp"
        if hint == "millions":
            return f"{val:.2f}M"
        if hint == "integer":
            return f"{int(round(val)):,}"
        if hint == "hhi":
            return f"{val:,.1f}"
        return f"{val:,.2f}"
    return str(val)


def _render_chart_svg(chart: ReportChartSpec) -> Markup:
    """Render a crisp, dependency-free inline SVG chart from a `ReportChartSpec`."""
    width = 760
    height = 240
    pad_l, pad_r, pad_t, pad_b = 64, 24, 28, 44
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    all_nums = [
        float(v)
        for s in chart.series
        for v in [*s.data, *s.secondary_data]
        if v is not None
    ]
    if not chart.categories or not all_nums:
        return Markup('<svg viewBox="0 0 760 60" xmlns="http://www.w3.org/2000/svg"><text x="20" y="34" fill="#64748B" font-size="12">No numeric data available for visualization.</text></svg>')

    min_v = min(0.0, min(all_nums))
    max_v = max(all_nums)
    if max_v <= min_v:
        max_v = min_v + 1.0
    span = max_v - min_v
    min_y = min_v - (0.08 * span if min_v < 0 else 0.0)
    max_y = max_v + 0.1 * span
    y_span = max(max_y - min_y, 1e-6)

    def _y_px(v: float) -> float:
        return pad_t + plot_h * (1.0 - (v - min_y) / y_span)

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{escape(chart.title)}">',
        '<rect x="0" y="0" width="760" height="240" fill="#FFFFFF"/>',
    ]

    # Horizontal gridlines & ticks
    for step in range(5):
        frac = step / 4.0
        val = min_y + y_span * frac
        yp = _y_px(val)
        parts.append(
            f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{width - pad_r}" y2="{yp:.1f}" stroke="#E2E8F0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_l - 8}" y="{yp + 3.5:.1f}" text-anchor="end" fill="#64748B" font-size="10" font-family="monospace">{val:,.1f}</text>'
        )

    if min_y < 0 < max_y:
        z_y = _y_px(0.0)
        parts.append(
            f'<line x1="{pad_l}" y1="{z_y:.1f}" x2="{width - pad_r}" y2="{z_y:.1f}" stroke="#94A3B8" stroke-width="1.2"/>'
        )

    n_cats = len(chart.categories)
    palette = ["#1D4ED8", "#DC2626", "#D97706", "#0F766E", "#64748B"]

    # X axis category labels
    for i, cat in enumerate(chart.categories):
        if chart.chart_type == "line":
            xp = pad_l + (plot_w * i / max(1, n_cats - 1)) if n_cats > 1 else pad_l + plot_w / 2.0
        else:
            xp = pad_l + plot_w * (i + 0.5) / max(1, n_cats)
        parts.append(
            f'<text x="{xp:.1f}" y="{height - 20}" text-anchor="middle" fill="#475569" font-size="10.5">{escape(str(cat))}</text>'
        )

    if chart.chart_type == "line":
        for s_idx, ser in enumerate(chart.series):
            col = ser.color or palette[s_idx % len(palette)]
            pts: list[str] = []
            for i, v in enumerate(ser.data):
                if v is None:
                    if len(pts) >= 2:
                        parts.append(
                            f'<polyline fill="none" stroke="{col}" stroke-width="2.2" points="{" ".join(pts)}"/>'
                        )
                    pts = []
                    continue
                xp = pad_l + (plot_w * i / max(1, n_cats - 1)) if n_cats > 1 else pad_l + plot_w / 2.0
                yp = _y_px(float(v))
                pts.append(f"{xp:.1f},{yp:.1f}")
                parts.append(f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="3.4" fill="{col}" stroke="#FFFFFF" stroke-width="1"/>')
            if len(pts) >= 2:
                parts.append(f'<polyline fill="none" stroke="{col}" stroke-width="2.2" points="{" ".join(pts)}"/>')
    else:
        n_ser = max(1, len(chart.series))
        group_w = plot_w / max(1, n_cats)
        bar_w = min(36.0, max(8.0, (group_w * 0.72) / n_ser))
        base_zero = _y_px(0.0 if min_y <= 0 <= max_y else min_y)
        for s_idx, ser in enumerate(chart.series):
            col = ser.color or palette[s_idx % len(palette)]
            for i, v in enumerate(ser.data):
                if v is None:
                    continue
                gx = pad_l + group_w * i + (group_w - bar_w * n_ser) / 2.0 + s_idx * bar_w
                yv = _y_px(float(v))
                top = min(yv, base_zero)
                bh = max(1.5, abs(base_zero - yv))
                parts.append(
                    f'<rect x="{gx:.1f}" y="{top:.1f}" width="{bar_w - 2:.1f}" height="{bh:.1f}" rx="1.5" fill="{col}"/>'
                )

    # Top-right compact legend
    lx = pad_l
    for s_idx, ser in enumerate(chart.series):
        col = ser.color or palette[s_idx % len(palette)]
        parts.append(f'<rect x="{lx}" y="6" width="10" height="10" rx="2" fill="{col}"/>')
        parts.append(f'<text x="{lx + 14}" y="14.5" fill="#0F172A" font-size="10.5">{escape(ser.name)}</text>')
        lx += min(175, max(85, len(ser.name) * 6.8 + 26))

    parts.append("</svg>")
    return Markup("\n".join(parts))


def render_report_html(artifact: ReportArtifact) -> str:
    """Render standalone publication-grade HTML with print-ready PDF CSS & vector SVG charts."""
    tmpl = _JINJA_ENV.get_template("report_article.html.j2")
    has_commentary_section = any(s.section_key == "strategic_commentary" for s in artifact.sections)
    return tmpl.render(
        artifact=artifact,
        fmt_cell=_format_cell,
        render_svg=_render_chart_svg,
        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
        has_commentary_section=has_commentary_section,
    )


def render_report_markdown(artifact: ReportArtifact) -> str:
    """Render reproducible GitHub-flavored Markdown briefing preserving full tables & citations."""
    tmpl = _MD_JINJA_ENV.get_template("report_document.md.j2")
    has_commentary_section = any(s.section_key == "strategic_commentary" for s in artifact.sections)
    return tmpl.render(
        artifact=artifact,
        fmt_cell=_format_cell,
        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
        has_commentary_section=has_commentary_section,
    )


def render_table_csv(table: ReportTableSpec) -> str:
    """Serialize one `ReportTableSpec` to UTF-8 BOM CSV preserving exact full-precision column values."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([col.label + (f" ({col.unit})" if col.unit else "") for col in table.columns])
    for row in table.rows:
        writer.writerow([row.get(col.key, "") for col in table.columns])
    return "\ufeff" + buf.getvalue()


def render_individual_table_csvs(artifact: ReportArtifact) -> dict[str, str]:
    """Return mapping `<table_id>.csv -> csv_text` across all sections in a report artifact."""
    out: dict[str, str] = {}
    for sec in artifact.sections:
        for tbl in sec.tables:
            out[f"{tbl.table_id}.csv"] = render_table_csv(tbl)
    return out


def render_report_csv_bundle(artifact: ReportArtifact) -> str:
    """Render unified multi-table UTF-8 BOM CSV export with explicit table & scope provenance columns."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "report_id",
            "dataset_version",
            "section_key",
            "table_id",
            "table_title",
            "row_index",
            "row_data_pairs",
        ]
    )
    for sec in artifact.sections:
        for tbl in sec.tables:
            col_labels = {col.key: f"{col.label}" + (f" [{col.unit}]" if col.unit else "") for col in tbl.columns}
            for r_idx, row in enumerate(tbl.rows, start=1):
                pairs = " | ".join(
                    f"{col_labels.get(k, k)}={row.get(k)}"
                    for k in [c.key for c in tbl.columns]
                )
                writer.writerow(
                    [
                        artifact.report_id,
                        artifact.dataset_version,
                        sec.section_key,
                        tbl.table_id,
                        tbl.title,
                        r_idx,
                        pairs,
                    ]
                )
    return "\ufeff" + buf.getvalue()


def render_report_json(artifact: ReportArtifact) -> str:
    """Serialize `ReportArtifact` to clean indented UTF-8 JSON."""
    return artifact.model_dump_json(indent=2)


def write_report_exports(
    artifact: ReportArtifact,
    *,
    json_path: str | Path | None = None,
    markdown_path: str | Path | None = None,
    html_path: str | Path | None = None,
    csv_dir: str | Path | None = None,
) -> dict[str, str]:
    """Write requested report export formats atomically to explicit output paths."""
    written: dict[str, str] = {}
    if json_path is not None:
        jp = Path(json_path)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(render_report_json(artifact), encoding="utf-8")
        written["json"] = jp.as_posix()
    if markdown_path is not None:
        mp = Path(markdown_path)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(render_report_markdown(artifact), encoding="utf-8")
        written["markdown"] = mp.as_posix()
    if html_path is not None:
        hp = Path(html_path)
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_text(render_report_html(artifact), encoding="utf-8")
        written["html"] = hp.as_posix()
    if csv_dir is not None:
        cdir = Path(csv_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        bundle_path = cdir / f"{artifact.report_id}_tables.csv"
        bundle_path.write_text(render_report_csv_bundle(artifact), encoding="utf-8")
        written["csv_bundle"] = bundle_path.as_posix()
        for fname, content in render_individual_table_csvs(artifact).items():
            tpath = cdir / fname
            tpath.write_text(content, encoding="utf-8")
    return written


def _safe_artifact_path(reports_dir: Path, report_id: str) -> Path:
    if not _SAFE_REPORT_ID_RE.fullmatch(report_id):
        raise ValueError(f"Invalid report_id '{report_id}'.")
    root = reports_dir.resolve()
    candidate = (root / f"{report_id}.json").resolve()
    if candidate.parent != root:
        raise ValueError(f"Unsafe artifact path resolution for '{report_id}'.")
    return candidate


def summarize_artifact(artifact: ReportArtifact) -> ReportArtifactSummary:
    """Create lightweight listing summary for API catalog endpoints."""
    return ReportArtifactSummary(
        report_id=artifact.report_id,
        report_title=artifact.report_title,
        subtitle=artifact.subtitle,
        report_type=artifact.report_type,
        industry_id=artifact.config.industry_id,
        reporting_period=artifact.config.reporting_period,
        comparison_period=artifact.config.comparison_period,
        company_ids=list(artifact.config.company_ids),
        reporting_scope=artifact.config.reporting_scope,
        synthesis_mode=artifact.generation_metadata.synthesis_mode_effective,
        dataset_version=artifact.dataset_version,
        index_version=artifact.index_version,
        generated_at=artifact.generated_at,
        content_sha256=artifact.content_sha256,
        review_state=artifact.validation.review_state,
        validation_passed=artifact.validation.validation_passed,
        material_changes_count=len(artifact.material_changes),
        sections_count=len(artifact.sections),
        sources_count=len(artifact.source_references),
    )


def load_saved_report_artifacts(reports_dir: str | Path) -> list[ReportArtifactSummary]:
    """Read bundled/saved JSON report artifacts without requiring directory writes."""
    rdir = Path(reports_dir)
    if not rdir.exists() or not rdir.is_dir():
        return []
    summaries: list[ReportArtifactSummary] = []
    for path in sorted(rdir.glob("*.json")):
        try:
            art = ReportArtifact.model_validate_json(path.read_text(encoding="utf-8"))
            summaries.append(summarize_artifact(art))
        except Exception:
            continue
    summaries.sort(key=lambda s: (s.report_type != "quarterly_industry_benchmark", s.report_id))
    return summaries


def load_saved_report_artifact(reports_dir: str | Path, report_id: str) -> ReportArtifact | None:
    """Safely load one saved JSON report artifact by validated `report_id` or friendly stem."""
    rdir = Path(reports_dir)
    path = _safe_artifact_path(rdir, report_id)
    if path.exists():
        return ReportArtifact.model_validate_json(path.read_text(encoding="utf-8"))
    if not rdir.exists() or not rdir.is_dir():
        return None
    for candidate in sorted(rdir.glob("*.json")):
        try:
            art = ReportArtifact.model_validate_json(candidate.read_text(encoding="utf-8"))
            if art.report_id == report_id:
                return art
        except Exception:
            continue
    return None
