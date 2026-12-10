"""Count-indexed deviations from basic strategy.

A deviation exists wherever the optimal action under a count-shifted
composition differs from basic strategy. The *index* is the true count at
which the flip happens -- e.g. "16 vs T: STAND at TC >= 0".

The method is basic-strategy generation, repeated:

1. For each true count on a grid, build the expected shoe at that count
   (``composition_for_true_count``) and price every chart cell against it,
   exactly as basic strategy prices them against a fresh shoe.
2. Walk each cell's best action outward from TC 0. The first count where
   it changes, in each direction, is a deviation.
3. Between the last grid count where basic strategy still wins and the
   first where it does not, the EV gap between the two actions moves
   almost linearly with the count (to first order a count *is* a linear
   change in the shoe), so the crossing is found by interpolating it.

Indexes are reported as that exact crossing (``16 v T: STAND at TC >=
+0.2``) rather than rounded; flooring or rounding for play is the
consumer's call, as with every true count in bjlab.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal, Mapping, Sequence

from ..core import Action, Rank, Rules
from ..core.counting import composition_for_true_count
from ..ev import ActionEVs, insurance_ev
from ..store import Store
from .basic import (
    ChartKey,
    Kind,
    decode_chart_key,
    encode_chart_key,
    price_cell,
    price_chart,
    strategy_rules,
)

Direction = Literal["at_or_above", "at_or_below"]

DEFAULT_TRUE_COUNTS = tuple(range(-5, 11))

# Store keys of deviation charts start with this, then the rules id, the
# count grid, and the pool depth.
DEVIATIONS_PREFIX = "strategy/deviations:"


@dataclass(frozen=True)
class Deviation:
    """One index play: take ``action`` instead of ``basic_action`` once the
    true count reaches ``index`` in ``direction``."""

    key: ChartKey
    index: float
    direction: Direction
    action: Action        # what to do when the index triggers
    basic_action: Action  # what basic strategy says otherwise

    def applies(self, true_count: float) -> bool:
        if self.direction == "at_or_above":
            return true_count >= self.index
        return true_count <= self.index

    def to_dict(self) -> dict:
        return {
            "key": encode_chart_key(self.key),
            "index": self.index,
            "direction": self.direction,
            "action": self.action.value,
            "basic_action": self.basic_action.value,
        }

    @staticmethod
    def from_dict(payload: dict) -> "Deviation":
        return Deviation(
            key=decode_chart_key(payload["key"]),
            index=payload["index"],
            direction=payload["direction"],
            action=Action(payload["action"]),
            basic_action=Action(payload["basic_action"]),
        )


@dataclass(frozen=True)
class DeviationChart:
    """Every deviation found for ``rules`` over ``true_counts``.

    A cell can carry two deviations, one each way from TC 0. A cell whose
    best action changes again further out (rare) records only the change
    nearest to TC 0.
    """

    rules: Rules
    deviations: tuple[Deviation, ...]
    true_counts: tuple[int, ...] = DEFAULT_TRUE_COUNTS
    decks_remaining: float | None = None

    def for_cell(self, key: ChartKey) -> tuple[Deviation, ...]:
        return tuple(d for d in self.deviations if d.key == key)

    def action_at(self, key: ChartKey, true_count: float) -> Action | None:
        """The deviation's action for this cell at ``true_count``, or None
        if basic strategy stands. Legality is still the caller's problem: a
        deviation to DOUBLE does not make a three-card hand doubleable."""
        for deviation in self.for_cell(key):
            if deviation.applies(true_count):
                return deviation.action
        return None

    def to_dict(self) -> dict:
        return {
            "rules": self.rules.to_dict(),
            "true_counts": list(self.true_counts),
            "decks_remaining": self.decks_remaining,
            "deviations": [d.to_dict() for d in self.deviations],
        }

    @staticmethod
    def from_dict(payload: dict) -> "DeviationChart":
        return DeviationChart(
            rules=Rules(**payload["rules"]),
            deviations=tuple(Deviation.from_dict(d) for d in payload["deviations"]),
            true_counts=tuple(payload["true_counts"]),
            decks_remaining=payload["decks_remaining"],
        )


def generate_deviations(
    rules: Rules,
    true_counts: Sequence[int] = DEFAULT_TRUE_COUNTS,
    store: Store | None = None,
    *,
    decks_remaining: float | None = None,
    progress: Callable[[int], None] | None = None,
) -> DeviationChart:
    """Derive (or fetch) the deviation chart for ``rules``.

    One whole-chart pricing per true count, so this costs roughly
    ``len(true_counts)`` basic-strategy charts, and count-shifted shoes are
    slower than fresh ones (fractional counts) -- over half an hour for a
    six-deck game on the default grid. Pass a ``store`` to keep the
    result; ``progress`` is called with each count as its pricing starts.

    ``decks_remaining`` is passed through to ``composition_for_true_count``
    (default: the whole shoe, which makes TC 0 exactly basic strategy).
    """
    rules = strategy_rules(rules)
    counts = tuple(sorted(set(true_counts) | {0}))

    def compute() -> DeviationChart:
        curves: dict[int, Mapping[ChartKey, ActionEVs]] = {}
        for tc in counts:
            if progress is not None:
                progress(tc)
            shoe = composition_for_true_count(rules, tc, decks_remaining)
            curves[tc] = price_chart(rules, shoe)
        return DeviationChart(
            rules=rules,
            deviations=find_deviations(curves),
            true_counts=counts,
            decks_remaining=decks_remaining,
        )

    if store is None:
        return compute()
    payload = store.get_or_compute(
        deviations_key(rules, counts, decks_remaining), lambda: compute().to_dict()
    )
    return DeviationChart.from_dict(payload)


def cell_deviations(
    kind: Kind,
    total: int,
    upcard: Rank,
    rules: Rules,
    true_counts: Sequence[int] = DEFAULT_TRUE_COUNTS,
    *,
    decks_remaining: float | None = None,
) -> tuple[Deviation, ...]:
    """The deviations of one cell: the same search ``generate_deviations``
    runs, for a single cell, which is how to ask about one index without
    pricing the whole chart."""
    key: ChartKey = (kind, total, upcard)
    curves = {
        tc: {key: price_cell(
            kind, total, upcard, rules,
            composition_for_true_count(rules, tc, decks_remaining),
        )}
        for tc in sorted(set(true_counts) | {0})
    }
    return find_deviations(curves)


def insurance_index(rules: Rules, decks_remaining: float | None = None) -> float:
    """The true count at or above which insurance is a good bet.

    Insurance is not a chart cell -- it is one yes/no decision against an
    ace -- so it gets its own search, on the same count-shifted shoes as
    the chart: the expected shoe at a true count, less the dealer's ace,
    priced by Layer 1's ``insurance_ev``. That EV is exactly linear in the
    true count (the share of tens is), so two counts pin the crossing down
    exactly. Six decks: about +3.2, against the published +3.
    """
    def ev_at(tc: float) -> float:
        shoe = composition_for_true_count(rules, tc, decks_remaining)
        return insurance_ev(shoe.remove(Rank.ACE))

    low, high = ev_at(0), ev_at(10)
    return 10 * (-low) / (high - low)


def deviations_key(
    rules: Rules, true_counts: Sequence[int], decks_remaining: float | None
) -> str:
    """Store key for a deviation chart."""
    grid = ",".join(str(tc) for tc in sorted(set(true_counts) | {0}))
    depth = "shoe" if decks_remaining is None else repr(float(decks_remaining))
    return f"{DEVIATIONS_PREFIX}{strategy_rules(rules).stable_id()}:{grid}:{depth}"


def find_deviations(
    curves: Mapping[int, Mapping[ChartKey, ActionEVs]],
) -> tuple[Deviation, ...]:
    """Deviations from a cell-by-cell pricing at each true count.

    ``curves[tc][key]`` is the cell's EVs at that count; the grid must
    include 0, where the basic action is read off.
    """
    above = sorted(tc for tc in curves if tc > 0)
    below = sorted((tc for tc in curves if tc < 0), reverse=True)
    deviations = []
    for key in curves[0]:
        curve = {tc: curves[tc][key] for tc in curves}
        for direction, walk in (("at_or_above", above), ("at_or_below", below)):
            found = _first_flip(key, curve, walk, direction)
            if found is not None:
                deviations.append(found)
    return tuple(deviations)


def _first_flip(
    key: ChartKey,
    curve: Mapping[int, ActionEVs],
    walk: Sequence[int],
    direction: Direction,
) -> Deviation | None:
    basic = curve[0].optimal
    last_basic = 0
    for tc in walk:
        action = curve[tc].optimal
        if action is basic:
            last_basic = tc
            continue
        return Deviation(
            key=key,
            index=_crossing(curve, basic, action, last_basic, tc),
            direction=direction,
            action=action,
            basic_action=basic,
        )
    return None


def _crossing(
    curve: Mapping[int, ActionEVs], basic: Action, action: Action, a: int, b: int
) -> float:
    """Where ``action`` overtakes ``basic`` between counts ``a`` (basic
    still best) and ``b`` (``action`` best), by linear interpolation of the
    EV gap ``EV(action) - EV(basic)``, which is <= 0 at ``a`` and > 0 at
    ``b``."""
    gap_a = curve[a].as_dict()[action] - curve[a].as_dict()[basic]
    gap_b = curve[b].as_dict()[action] - curve[b].as_dict()[basic]
    return a + (b - a) * (-gap_a) / (gap_b - gap_a)
