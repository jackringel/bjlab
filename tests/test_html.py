"""HTML chart rendering."""

import json
import re
from pathlib import Path

from bjlab import Action, Rank, Rules
from bjlab.strategy import Deviation, DeviationChart, StrategyChart, chart_html, chart_page

GOLDEN = Path(__file__).parent / "data" / "basic_6d_h17_das_ls.json"
CHART = StrategyChart.from_dict(json.loads(GOLDEN.read_text(encoding="utf-8")))


def cell(html: str, title_start: str) -> str:
    """The <td> whose tooltip starts with ``title_start``."""
    match = re.search(rf'<td[^>]*title="{re.escape(title_start)}[^"]*"[^>]*>[^<]*</td>', html)
    assert match, title_start
    return match.group(0)


def test_every_cell_is_drawn_with_its_code():
    html = chart_html(CHART)
    assert html.count("<td") == len(CHART.table)
    assert ">Rh</td>" in cell(html, "hard 16 v T")
    assert ">P</td>" in cell(html, "8,8 v 6")
    assert ">Ds</td>" in cell(html, "soft 18 v 2")


def test_cells_are_coloured_by_play():
    html = chart_html(CHART)
    assert "#eda100" in cell(html, "hard 16 v T")  # surrender: yellow
    assert "#e34948" in cell(html, "hard 17 v T")  # stand: red
    assert "#008300" in cell(html, "hard 12 v 2")  # hit: green


def test_tooltip_ranks_the_evs():
    tooltip = cell(chart_html(CHART), "hard 16 v T")
    lines = re.search(r'title="([^"]*)"', tooltip).group(1).split("\n")
    assert lines[0] == "hard 16 v T: surrender"
    assert lines[1].split()[0] == "surrender"  # best first


def test_deviation_cells_are_marked():
    deviations = DeviationChart(rules=Rules(), deviations=(Deviation(
        key=("hard", 16, Rank.TEN), index=0.65, direction="at_or_above",
        action=Action.STAND, basic_action=Action.SURRENDER,
    ),))
    html = chart_html(CHART, deviations)
    marked = cell(html, "hard 16 v T")
    assert 'class="bj-dev"' in marked and "stand at TC &gt;= +0.7" in marked
    assert html.count('class="bj-dev"') == 1
    assert "index play" in html and "index play" not in chart_html(CHART)


def test_page_is_a_complete_document():
    page = chart_page(CHART)
    assert page.startswith("<!doctype html>") and "<title>Basic strategy</title>" in page
    assert "6 decks, H17" in page
