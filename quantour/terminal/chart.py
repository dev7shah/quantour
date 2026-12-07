"""Sub-cell financial charts for terminals using standard Unicode glyphs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from itertools import groupby
import math

from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.widget import Widget

from quantour.terminal.present import PALETTE, number, numeric

MUTED = "#9eb4cb"
GRID = "#344b63"
AXIS = "#627c96"
ACCENT = "#8bddf3"
DOTS = ((1, 8), (2, 16), (4, 32), (64, 128))
BAR_BLOCKS = {9: "▔", 27: "▀", 192: "▂", 228: "▄", 246: "▆", 255: "█"}


@dataclass(frozen=True)
class ChartData:
    categories: tuple[str, ...]
    series: dict[str, tuple[float | None, ...]]
    unit: str
    bars: bool = False


def axis_ticks(values: list[float], *, bars: bool, steps: int) -> tuple[float, ...]:
    low, high = min(values), max(values)
    if bars:
        low, high = min(low, 0), max(high, 0)
    if low == high:
        padding = abs(low) * 0.05 or 1
        low, high = (0, padding) if bars else (low - padding, high + padding)
    rough = (high - low) / steps
    power = 10 ** math.floor(math.log10(rough))
    step = next(value * power for value in (1, 2, 2.5, 5, 10) if value * power >= rough)
    start = math.floor(low / step + 1e-10)
    stop = math.ceil(high / step - 1e-10)
    return tuple(index * step for index in range(start, stop + 1))


def axis_labels(ticks: tuple[float, ...]) -> list[str]:
    magnitude = max(map(abs, ticks))
    scale, suffix = next((factor, name) for factor, name in
                         ((1e9, "B"), (1e6, "M"), (1e3, "K"), (1, "")) if magnitude >= factor or factor == 1)
    interval = (ticks[1] - ticks[0]) / scale
    digits = max(0, math.ceil(-math.log10(interval)))
    if not math.isclose(interval, round(interval, digits)):
        digits += 1
    labels = []
    for tick in ticks:
        formatted = f"{tick / scale:.{digits}f}"
        if "." in formatted:
            formatted = formatted.rstrip("0").rstrip(".")
        labels.append(formatted.replace("-", "−") + suffix)
    return labels


def curve(values: list[float], *, index: int, t: float, slopes: list[float]) -> float:
    """Interpolate between adjacent reports without creating a new peak or trough."""
    delta = values[index + 1] - values[index]
    left = slopes[index]
    right = slopes[index + 1]
    return values[index] + t * (left + t * (3 * delta - 2 * left - right + t * (left + right - 2 * delta)))


def monotone_slopes(values: list[float]) -> list[float]:
    differences = [right - left for left, right in zip(values, values[1:])]
    return [
        differences[0],
        *(2 * left * right / (left + right) if left * right > 0 else 0.0
          for left, right in zip(differences, differences[1:])),
        differences[-1],
    ]


class Canvas:
    """A plot with two horizontal and four vertical dots per terminal cell."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width * 2
        self.height = height * 4
        self.dots: dict[tuple[int, int], tuple[int, str]] = {}
        self.markers: dict[tuple[int, int], tuple[str, str]] = {}

    def pixel(self, x: int, y: int, color: str) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            key = (x // 2, y // 4)
            bits, _ = self.dots.get(key, (0, color))
            self.dots[key] = (bits | DOTS[y % 4][x % 2], color)

    def line(self, x: int, last_y: int, y: int, color: str) -> None:
        for next_y in range(min(last_y, y), max(last_y, y) + 1):
            self.pixel(x, next_y, color)

    def point(self, x: int, y: int, color: str, selected: bool) -> None:
        self.markers[(x // 2, y // 4)] = ("●" if selected else "•", f"bold {color}")

    def glyph(self, col: int, row: int, *, bars: bool) -> tuple[str, str] | None:
        key = (col, row)
        if key in self.markers:
            return self.markers[key]
        if key in self.dots:
            bits, color = self.dots[key]
            if bars and bits in BAR_BLOCKS:
                return BAR_BLOCKS[bits], color
            if bars and bits == 63:
                return "▂", f"#0e1825 on {color}"
            return chr(0x2800 + bits), color
        return None


def draw_series(
    canvas: Canvas,
    points: tuple[float | None, ...],
    x_positions: list[int],
    y_position: Callable[[float], int],
    color: str,
    selected: int,
) -> None:
    for observed, segments in groupby(enumerate(points), key=lambda item: item[1] is not None):
        if not observed:
            continue
        segment = list(segments)
        if len(segment) > 1:
            values = [value for _, value in segment]
            slopes = monotone_slopes(values)
            for index, ((left, first), (right, _)) in enumerate(zip(segment, segment[1:])):
                start, end = x_positions[left], x_positions[right]
                last_y = y_position(first)
                for x in range(start, end + 1):
                    ratio = (x - start) / max(1, end - start)
                    y = y_position(curve(values, index=index, t=ratio, slopes=slopes))
                    canvas.line(x, last_y, y, color)
                    last_y = y
        for index, value in segment:
            canvas.point(x_positions[index], y_position(value), color, index == selected)


def draw_bars(
    canvas: Canvas,
    points: tuple[float | None, ...],
    x_positions: list[int],
    y_position: Callable[[float], int],
    color: str,
    *,
    series_index: int,
    series_count: int,
) -> None:
    spacing = canvas.width / (2 * len(x_positions))
    width = min(7, max(1, int(spacing * 0.72 / series_count)))
    offset = (series_index - (series_count - 1) / 2) * (width + 1)
    zero = round(y_position(0) / 4) * 4
    for center, value in zip(x_positions, points):
        if value is None or value == 0:
            continue
        edge = y_position(value)
        left = round(center / 2 + offset - (width - 1) / 2) * 2
        # Anchor all bars at zero and keep even sub-pixel positive/negative values visible.
        top = edge if value > 0 else zero + 1
        bottom = zero - 1 if value > 0 else edge
        if top > bottom:
            top = bottom = max(0, min(canvas.height - 1, zero - (1 if value > 0 else -1)))
        for x in range(left, left + width * 2):
            canvas.line(x, top, bottom, color)


def axis_row(width: int, centers: list[int], strings: list[str], selected: int) -> Text:
    """Fit labels around ticks while reserving room for the inspected category."""
    slots = []
    others = [index for index in range(len(centers)) if index != selected]
    for index in [selected, 0, len(centers) - 1, *others]:
        if any(index == item[2] for item in slots):
            continue
        text = strings[index]
        size = cell_len(text)
        if not text or size > width:
            continue
        start = max(0, min(centers[index] - size // 2, width - size))
        stop = start + size
        if any(start <= other_end and stop >= other_start for other_start, other_end, _, _ in slots):
            continue
        slots.append((start, stop, index, text))
    out, position = Text(), 0
    for start, stop, index, text in sorted(slots):
        out.append(" " * (start - position))
        out.append(text, f"bold {ACCENT}" if index == selected else MUTED)
        position = stop
    return out


def legend_rows(data: ChartData, width: int, selected: int) -> list[Text]:
    rows = [Text()]
    for index, (title, points) in enumerate(data.series.items()):
        item = Text("● ", style=PALETTE[index % len(PALETTE)])
        item.append(title + "  ", MUTED)
        item.append(number(points[selected]), "bold")
        item.truncate(width, overflow="ellipsis")
        if rows[-1] and cell_len(rows[-1].plain + "    " + item.plain) > width:
            if len(rows) == 2:
                rows[-1].append("    …", MUTED)
                rows[-1].truncate(width, overflow="ellipsis")
                break
            rows.append(Text())
        if rows[-1]:
            rows[-1].append("    ")
        rows[-1].append_text(item)
    return rows


def render_chart(data: ChartData, width: int, height: int, *, selected: int,
                 focused: bool) -> tuple[Text, list[int]]:
    values = [point for points in data.series.values() for point in points if point is not None]
    if not values or not data.categories:
        return Text("No verified values for this selection", style=MUTED), []
    if width < 21 or height < 7:
        return Text("Resize to view chart", style=MUTED), []

    single_bars = data.bars and len(data.series) == 1
    single_values = next(iter(data.series.values())) if single_bars else ()
    heading = Text(data.unit or "Value", style=MUTED)
    detail = data.categories[selected]
    if single_bars:
        detail += f" · {number(single_values[selected])}"
    if focused:
        detail += "  ◀ ▶"
    gap = width - cell_len(heading.plain) - cell_len(detail)
    if gap > 0:
        heading.append(" " * gap + detail, f"bold {ACCENT}")

    legend = [] if single_bars else legend_rows(data, width, selected)
    graph_height = height - 3 - len(legend) - single_bars
    ticks = axis_ticks(values, bars=data.bars, steps=max(2, min(5, graph_height // 3)))
    labels = axis_labels(ticks)
    gutter = max(map(cell_len, labels)) + 2
    plot_width = width - gutter
    if plot_width < 10:
        return Text("Resize to view chart", style=MUTED), []

    canvas = Canvas(plot_width, graph_height)
    count = len(data.categories)
    if data.bars:
        x_positions = [round((index + 0.5) * (canvas.width - 1) / count) for index in range(count)]
    else:
        x_positions = [round(2 + index * (canvas.width - 5) / (count - 1)) for index in range(count)] if count > 1 else [canvas.width // 2]
    columns = [x // 2 for x in x_positions]
    low, high = ticks[0], ticks[-1]

    def y_position(value: float) -> int:
        last = canvas.height - 1
        return max(0, min(last, round((high - value) / (high - low) * last)))

    for index, points in enumerate(data.series.values()):
        color = PALETTE[index % len(PALETTE)]
        if data.bars:
            draw_bars(canvas, points, x_positions, y_position, color,
                      series_index=index, series_count=len(data.series))
        else:
            draw_series(canvas, points, x_positions, y_position, color, selected)
    guides = {y_position(tick) // 4: (text, tick == 0 and low < 0 < high)
              for tick, text in zip(ticks, labels)}
    out = Text(no_wrap=True, overflow="crop")
    out.append_text(heading)
    out.append("\n")
    for row in legend:
        out.append_text(row)
        out.append("\n")

    for row in range(graph_height):
        tick, at_zero = guides.get(row, ("", False))
        out.append(tick.rjust(gutter - 2), MUTED)
        out.append(" ├" if tick else " │", AXIS)
        for col in range(plot_width):
            glyph = canvas.glyph(col, row, bars=data.bars)
            if not glyph and focused and col == columns[selected]:
                glyph = ("┆", AXIS)
            if not glyph:
                glyph = ("─", AXIS) if at_zero else ("·", GRID) if tick and col % 2 == 0 else (" ", "")
            out.append(*glyph)
        out.append("\n")

    out.append(" " * (gutter - 1) + "└", AXIS)
    for col in range(plot_width):
        out.append("┬" if col in columns else "─", ACCENT if col == columns[selected] else AXIS)
    out.append("\n" + " " * gutter)
    out.append_text(axis_row(plot_width, columns, list(data.categories), selected))
    if single_bars:
        out.append("\n" + " " * gutter)
        out.append_text(axis_row(plot_width, columns, [number(v) for v in single_values], selected))
    return out, [gutter + col for col in columns]


class Chart(Widget, can_focus=True):
    """Render smooth trends, signed bars and an inspector for the original values."""

    DEFAULT_CSS = """
    Chart { width: 1fr; height: 1fr; padding: 0 1; background: #0e1825; border: solid #344b65; }
    Chart:focus { border: solid #71cfe8; }
    """
    BINDINGS = [
        Binding("left", "step(-1)", "Previous point", show=False),
        Binding("right", "step(1)", "Next point", show=False),
        Binding("home", "edge(False)", "First point", show=False),
        Binding("end", "edge(True)", "Last point", show=False),
    ]

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.data = ChartData((), {}, "")
        self.selected = 0
        self._click_targets: list[int] = []
        self.tooltip = "Click a point or focus the chart and use the arrow keys to see reported values."

    def draw(self, periods: list[str], series: dict[str, list], units: str, *, bars=False) -> None:
        previous = self.data
        count = len(periods)
        self.data = ChartData(tuple(periods), {
            name: tuple(v if numeric(v) else None for v in points[:count]) + (None,) * max(0, count - len(points))
            for name, points in series.items()
        }, units, bars)
        if self.data.categories != previous.categories or self.data.series.keys() != previous.series.keys():
            self.selected = (0 if bars else count - 1) if count else 0
        self.refresh()

    def render(self) -> Text:
        content, self._click_targets = render_chart(
            self.data, self.content_size.width, self.content_size.height,
            selected=self.selected, focused=self.has_focus,
        )
        return content

    def action_step(self, delta: int) -> None:
        self._select(self.selected + delta)

    def action_edge(self, last: bool) -> None:
        self._select(len(self.data.categories) - 1 if last else 0)

    def _select(self, index: int) -> None:
        if self.data.categories:
            self.selected = min(max(0, index), len(self.data.categories) - 1)
            self.refresh()

    def on_click(self, event: events.Click) -> None:
        offset = event.get_content_offset(self)
        if offset is not None and self._click_targets:
            self._select(min(range(len(self._click_targets)), key=lambda idx: abs(self._click_targets[idx] - offset.x)))

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()
