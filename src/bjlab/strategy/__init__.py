"""Layer 2: strategy charts.

Runs Layer 1 across every spot to produce a ``StrategyChart`` (basic
strategy, fresh-shoe composition) and a ``DeviationChart`` (where the
optimal action flips as the composition shifts with the true count).
Charts are cached by the id of ``strategy_rules(rules)`` -- the rules
that can move a cell. Basic strategy is validated in
tests against the published chart; deviations (and the insurance index)
against the Illustrious 18.
"""

from .basic import (
    ChartKey,
    Kind,
    StrategyChart,
    basic_strategy_key,
    chart_rows,
    generate_basic_strategy,
    price_cell,
    representative_hands,
    strategy_rules,
)
from .deviations import (
    Deviation,
    DeviationChart,
    cell_deviations,
    deviations_key,
    generate_deviations,
    insurance_index,
)
from .html import chart_html, chart_page
from .library import SavedCharts, saved_basic_strategies, saved_charts, saved_deviation_charts
from .render import cell_code, describe_rules, render_chart, render_deviations

__all__ = [
    "ChartKey",
    "Kind",
    "StrategyChart",
    "basic_strategy_key",
    "chart_rows",
    "generate_basic_strategy",
    "price_cell",
    "representative_hands",
    "strategy_rules",
    "Deviation",
    "DeviationChart",
    "cell_deviations",
    "deviations_key",
    "generate_deviations",
    "insurance_index",
    "chart_html",
    "chart_page",
    "SavedCharts",
    "saved_basic_strategies",
    "saved_charts",
    "saved_deviation_charts",
    "cell_code",
    "describe_rules",
    "render_chart",
    "render_deviations",
]
