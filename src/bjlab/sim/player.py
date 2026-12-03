"""The simulated player: what they count, and how they decide.

The player counts Hi-Lo on every card they see and plays from the Layer 2
charts: basic strategy, overridden by a deviation once the true count
reaches its index. The player never sees an EV -- only charts and a count,
which is exactly what a real counter has at the table.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..core import CARDS_PER_DECK, HILO_TAGS, Action, DecisionContext, Rank
from ..strategy import ChartKey, Deviation, DeviationChart, StrategyChart


class Counter:
    """A Hi-Lo running count since the last shuffle.

    The true count divides by the decks the player has *not seen* -- the
    undealt shoe, plus the dealer's hole card while it is face down --
    exact, no flooring (see ``bjlab.core.counting``).
    """

    def __init__(self) -> None:
        self.running = 0

    def see(self, card: Rank) -> None:
        self.running += HILO_TAGS[card]

    def reset(self) -> None:
        self.running = 0

    def true_count(self, cards_unseen: int) -> float:
        return self.running / (cards_unseen / CARDS_PER_DECK)


@dataclass
class Player:
    """Plays ``chart``, deviating per ``deviations`` when given.

    ``insurance_index`` is the true count at or above which the player
    takes insurance; None means never (which is what basic strategy says).
    """

    chart: StrategyChart
    deviations: DeviationChart | None = None
    insurance_index: float | None = None
    _by_cell: dict[ChartKey, list[Deviation]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Indexed by cell once, rather than scanning every deviation at
        # every decision.
        self._by_cell = defaultdict(list)
        if self.deviations is not None:
            for deviation in self.deviations.deviations:
                self._by_cell[deviation.key].append(deviation)

    def decide(self, ctx: DecisionContext, true_count: float) -> Action:
        """The action for this spot: a deviation if one triggers and is
        legal here, otherwise the chart's (best legal) action."""
        legal = ctx.available_actions()
        key = self.chart.key_for(ctx.hand, ctx.upcard)
        for deviation in self._by_cell.get(key, ()):
            if deviation.applies(true_count) and deviation.action in legal:
                return deviation.action
        return self.chart.best_legal(ctx.hand, ctx.upcard, legal)

    def takes_insurance(self, true_count: float) -> bool:
        return self.insurance_index is not None and true_count >= self.insurance_index
