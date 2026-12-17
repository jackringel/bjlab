"""Charts as colour-coded HTML tables.

The same cells as ``render.render_chart`` (same codes, same fallbacks),
with each cell coloured by its play and its EVs on hover -- and, given a
deviation chart, a marker on every cell with an index play, whose indexes
also show on hover.

``chart_html`` is a fragment (the UI embeds it); ``chart_page`` wraps it
into a standalone page (``bjlab charts N --html``).

Colours: one hue per play, checked with the data-viz palette validator
for every pair (every play sits next to every other somewhere in a chart).
No five hues clear every check against both light and dark backgrounds,
so the chart always sits on its own light card. On that card the worst
pair still sits in the colour-blind "floor" band, which is acceptable only
because colour is never the only signal: every cell also carries its
code.
"""

from __future__ import annotations

from html import escape

from ..core import Action
from ..ev import ActionEVs
from .basic import ChartKey, StrategyChart
from .deviations import Deviation, DeviationChart
from .render import (
    ACTION_LETTERS,
    UPCARD_LABELS,
    UPCARD_ORDER,
    cell_code,
    describe_rules,
    display_rows,
    row_label,
)

# (fill, ink for the code inside it). Ink is white except on yellow.
_COLOURS = {
    Action.HIT: ("#008300", "#ffffff"),        # green
    Action.STAND: ("#e34948", "#ffffff"),      # red
    Action.DOUBLE: ("#2a78d6", "#ffffff"),     # blue
    Action.SPLIT: ("#1baf7a", "#ffffff"),      # aqua
    Action.SURRENDER: ("#eda100", "#0b0b0b"),  # yellow
}
_NAMES = {
    Action.HIT: "Hit",
    Action.STAND: "Stand",
    Action.DOUBLE: "Double",
    Action.SPLIT: "Split",
    Action.SURRENDER: "Surrender",
}

_STYLE = """
<style>
.bj-chart { color-scheme: light; background: #fcfcfb; color: #0b0b0b;
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  border-radius: 8px; padding: 16px; display: inline-block; max-width: 100%;
  overflow-x: auto; box-sizing: border-box; }
.bj-chart h3 { font-size: 15px; font-weight: 600; margin: 0 0 4px; }
.bj-chart .bj-sub { font-size: 12px; color: #52514e; margin: 0 0 12px; }
.bj-chart .bj-legend { display: flex; flex-wrap: wrap; gap: 6px 14px;
  font-size: 12px; color: #52514e; margin: 0 0 12px; }
.bj-chart .bj-legend span { display: inline-flex; align-items: center; gap: 5px; }
.bj-chart .bj-swatch { width: 12px; height: 12px; border-radius: 3px; display: inline-block; }
.bj-chart table { border-collapse: separate; border-spacing: 2px; }
.bj-chart th { font-size: 12px; font-weight: 500; color: #52514e;
  font-variant-numeric: tabular-nums; padding: 0 6px; }
.bj-chart th.bj-row { text-align: right; white-space: nowrap; }
.bj-chart th.bj-group { text-align: left; color: #0b0b0b; font-weight: 600;
  padding: 10px 0 2px; }
.bj-chart td { width: 34px; height: 24px; border-radius: 4px; text-align: center;
  font-size: 12px; font-weight: 600; position: relative; cursor: default; }
.bj-chart td.bj-dev::after { content: ""; position: absolute; top: 3px; right: 3px;
  width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
</style>
"""

_GROUPS = {"hard": "Hard totals", "soft": "Soft totals", "pair": "Pairs"}


def chart_html(chart: StrategyChart, deviations: DeviationChart | None = None) -> str:
    """The chart as an HTML fragment: a style block plus one table."""
    by_cell: dict[ChartKey, list[Deviation]] = {}
    for deviation in (deviations.deviations if deviations else ()):
        by_cell.setdefault(deviation.key, []).append(deviation)

    header = "".join(f"<th>{label}</th>" for label in UPCARD_LABELS)
    rows = []
    previous_kind = None
    for kind, total in display_rows():
        if kind != previous_kind:
            rows.append(
                f'<tr><th class="bj-group" colspan="{len(UPCARD_LABELS) + 1}">'
                f"{_GROUPS[kind]}</th></tr>"
            )
            rows.append(f"<tr><th></th>{header}</tr>")
            previous_kind = kind
        label = row_label(kind, total)
        cells = "".join(
            _cell(chart, (kind, total, upcard), label, upcard_label, by_cell)
            for upcard, upcard_label in zip(UPCARD_ORDER, UPCARD_LABELS)
        )
        rows.append(f'<tr><th class="bj-row">{escape(label)}</th>{cells}</tr>')

    legend = "".join(
        f'<span><i class="bj-swatch" style="background:{fill}"></i>{_NAMES[action]}</span>'
        for action, (fill, _) in _COLOURS.items()
    )
    if deviations:
        legend += "<span>&#9679; index play (hover for the count)</span>"
    subtitle = (
        "Second letter: what to do when the first play is not allowed "
        "(Dh = double, else hit). Hover a cell for its EVs."
    )
    return (
        f"{_STYLE}<div class=\"bj-chart\">"
        f"<h3>Basic strategy: {escape(describe_rules(chart.rules))}</h3>"
        f'<p class="bj-sub">{subtitle}</p>'
        f'<div class="bj-legend">{legend}</div>'
        f"<table>{''.join(rows)}</table></div>"
    )


def chart_page(chart: StrategyChart, deviations: DeviationChart | None = None) -> str:
    """``chart_html`` as a standalone page."""
    return (
        "<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Basic strategy</title>"
        "<style>body { margin: 0; padding: 16px; background: #f9f9f7; }</style>"
        f"</head><body>{chart_html(chart, deviations)}</body></html>\n"
    )


def _cell(
    chart: StrategyChart,
    key: ChartKey,
    spot: str,
    upcard_label: str,
    by_cell: dict[ChartKey, list[Deviation]],
) -> str:
    action = chart.table[key]
    evs = chart.evs.get(key)
    code = cell_code(evs) if evs else ACTION_LETTERS[action]
    fill, ink = _COLOURS[action]

    tooltip = [f"{spot} v {upcard_label}: {_NAMES[action].lower()}"]
    if evs:
        tooltip += _ev_lines(evs)
    for deviation in by_cell.get(key, ()):
        sign = ">=" if deviation.direction == "at_or_above" else "<="
        tooltip.append(
            f"Index: {deviation.action.value.lower()} at TC {sign} {deviation.index:+.1f}"
        )

    css_class = ' class="bj-dev"' if key in by_cell else ""
    title = escape("\n".join(tooltip))
    return (
        f'<td{css_class} style="background:{fill};color:{ink}" '
        f'title="{title}">{code}</td>'
    )


def _ev_lines(evs: ActionEVs) -> list[str]:
    ranked = sorted(evs.as_dict().items(), key=lambda item: item[1], reverse=True)
    return [f"  {action.value.lower():<9} {ev:+.4f}" for action, ev in ranked]
