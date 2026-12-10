"""Charts already in a store: everything generated so far, loaded back.

Generating a chart is the expensive step, so every chart lands in the
store (``~/.bjlab/cache`` from the CLI). This is the way back in: list
what is there without knowing the rules ids, and load it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core import Rules
from ..store import Store
from .basic import BASIC_STRATEGY_PREFIX, StrategyChart
from .deviations import DEVIATIONS_PREFIX, DeviationChart
from .render import describe_rules


@dataclass(frozen=True)
class SavedCharts:
    """Everything saved for one ruleset. A ruleset can have deviations
    without basic strategy (they are generated separately), and several
    deviation charts (different count grids or depths), widest first."""

    rules: Rules
    basic: StrategyChart | None
    deviations: tuple[DeviationChart, ...]

    @property
    def description(self) -> str:
        return describe_rules(self.rules)


def saved_charts(store: Store) -> list[SavedCharts]:
    """Every ruleset with a saved chart of either kind, sorted by rules
    summary."""
    basics = {chart.rules: chart for chart in saved_basic_strategies(store)}
    deviations: dict[Rules, list[DeviationChart]] = {}
    for chart in saved_deviation_charts(store):
        deviations.setdefault(chart.rules, []).append(chart)

    def widest_first(chart: DeviationChart) -> tuple:
        return (chart.decks_remaining is not None, -len(chart.true_counts))

    found = [
        SavedCharts(
            rules=rules,
            basic=basics.get(rules),
            deviations=tuple(sorted(deviations.get(rules, ()), key=widest_first)),
        )
        for rules in basics.keys() | deviations.keys()
    ]
    return sorted(found, key=lambda saved: saved.description)


def saved_basic_strategies(store: Store) -> list[StrategyChart]:
    """Every basic-strategy chart in ``store``, sorted by rules summary."""
    charts = [
        StrategyChart.from_dict(store.get(key))
        for key in store.keys(BASIC_STRATEGY_PREFIX)
    ]
    return sorted(charts, key=lambda chart: describe_rules(chart.rules))


def saved_deviation_charts(store: Store) -> list[DeviationChart]:
    """Every deviation chart in ``store``, sorted by rules summary."""
    charts = [
        DeviationChart.from_dict(store.get(key))
        for key in store.keys(DEVIATIONS_PREFIX)
    ]
    return sorted(charts, key=lambda chart: describe_rules(chart.rules))
