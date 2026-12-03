"""Layer 2 deviations.

Fast tests drive the search with hand-made EV curves; a couple of cheap
cells are derived live. The full Illustrious 18 check -- every index
re-derived from first principles -- takes a few minutes and runs under
``pytest --runslow``.
"""

import pytest

from bjlab import Action, Rank, Rules
from bjlab.ev import ActionEVs
from bjlab.strategy import (
    Deviation,
    DeviationChart,
    cell_deviations,
    insurance_index,
    render_deviations,
)
from bjlab.strategy.deviations import find_deviations

KEY = ("hard", 16, Rank.TEN)


def linear_curve(hit_at_zero, slope, counts=range(-3, 4)):
    """Stand gains ``slope`` on hit per true count; hit leads at TC 0 by
    ``hit_at_zero``."""
    return {
        tc: {KEY: ActionEVs(stand=-0.54 + slope * tc, hit=-0.54 + hit_at_zero)}
        for tc in counts
    }


# --------------------------------------------------------------------------
# The search
# --------------------------------------------------------------------------

def test_the_index_is_where_the_ev_gap_crosses_zero():
    # Hit leads by 0.01 at TC 0 and stand gains 0.04 a count: they cross
    # at TC +0.25.
    (deviation,) = find_deviations(linear_curve(hit_at_zero=0.01, slope=0.04))
    assert deviation.key == KEY
    assert deviation.basic_action is Action.HIT
    assert deviation.action is Action.STAND
    assert deviation.direction == "at_or_above"
    assert deviation.index == pytest.approx(0.25)


def test_a_falling_count_gives_a_deviation_below_zero():
    # Stand leads at 0 (hit 0.01 behind) and loses 0.02 per count the
    # count *falls*.
    (deviation,) = find_deviations(linear_curve(hit_at_zero=-0.01, slope=0.02))
    assert deviation.basic_action is Action.STAND
    assert deviation.action is Action.HIT
    assert deviation.direction == "at_or_below"
    assert deviation.index == pytest.approx(-0.5)


def test_no_flip_inside_the_grid_means_no_deviation():
    assert find_deviations(linear_curve(hit_at_zero=0.5, slope=0.01)) == ()


def test_a_cell_can_deviate_both_ways():
    # Basic: stand. Hit wins below -1.5, double above +2.5.
    curve = {
        tc: {KEY: ActionEVs(stand=0.0, hit=-0.15 - 0.1 * tc, double=-0.25 + 0.1 * tc)}
        for tc in range(-3, 4)
    }
    below, above = sorted(find_deviations(curve), key=lambda d: d.index)
    assert (below.action, below.direction) == (Action.HIT, "at_or_below")
    assert below.index == pytest.approx(-1.5)
    assert (above.action, above.direction) == (Action.DOUBLE, "at_or_above")
    assert above.index == pytest.approx(2.5)


# --------------------------------------------------------------------------
# Deviation and DeviationChart
# --------------------------------------------------------------------------

def test_deviation_applies_on_its_side_of_the_index():
    above = Deviation(KEY, 0.2, "at_or_above", Action.STAND, Action.HIT)
    assert above.applies(0.2) and above.applies(3) and not above.applies(0.1)
    below = Deviation(KEY, -1.0, "at_or_below", Action.HIT, Action.STAND)
    assert below.applies(-1.0) and not below.applies(-0.5)


def test_chart_lookup_and_round_trip():
    chart = DeviationChart(
        rules=Rules(),
        deviations=(Deviation(KEY, 0.2, "at_or_above", Action.STAND, Action.HIT),),
    )
    assert chart.action_at(KEY, 1.0) is Action.STAND
    assert chart.action_at(KEY, 0.0) is None
    assert chart.action_at(("hard", 15, Rank.TEN), 9.0) is None
    assert DeviationChart.from_dict(chart.to_dict()) == chart
    assert "hard 16 v T" in render_deviations(chart)


# --------------------------------------------------------------------------
# Derived live, from first principles
# --------------------------------------------------------------------------

NO_SURRENDER_S17 = Rules(dealer_hits_soft_17=False, late_surrender=False)


def test_sixteen_against_a_ten_stands_on_any_positive_count():
    """The most famous index in blackjack, published as 0: hit at a
    neutral shoe, stand as soon as the count is positive -- so the exact
    crossing sits between 0 and +1."""
    (deviation,) = cell_deviations("hard", 16, Rank.TEN, NO_SURRENDER_S17, range(-1, 3))
    assert deviation.action is Action.STAND and deviation.direction == "at_or_above"
    assert 0 < deviation.index < 1


def test_fifteen_against_a_ten_stands_at_plus_four():
    (deviation,) = cell_deviations("hard", 15, Rank.TEN, NO_SURRENDER_S17, range(0, 7))
    assert deviation.action is Action.STAND
    assert deviation.index == pytest.approx(4, abs=1)


# The Illustrious 18 less insurance (tested on its own below), as
# published for multi-deck S17 games: the play taken at or beyond the
# index, and the index. Indexes below zero are where basic strategy's
# stand gives way to a hit.
ILLUSTRIOUS_18 = [
    ("hard", 16, Rank.TEN, Action.STAND, 0),
    ("hard", 15, Rank.TEN, Action.STAND, 4),
    ("pair", 10, Rank.FIVE, Action.SPLIT, 5),
    ("pair", 10, Rank.SIX, Action.SPLIT, 4),
    ("hard", 10, Rank.TEN, Action.DOUBLE, 4),
    ("hard", 12, Rank.THREE, Action.STAND, 2),
    ("hard", 12, Rank.TWO, Action.STAND, 3),
    ("hard", 11, Rank.ACE, Action.DOUBLE, 1),
    ("hard", 9, Rank.TWO, Action.DOUBLE, 1),
    ("hard", 10, Rank.ACE, Action.DOUBLE, 4),
    ("hard", 9, Rank.SEVEN, Action.DOUBLE, 3),
    ("hard", 16, Rank.NINE, Action.STAND, 5),
    ("hard", 13, Rank.TWO, Action.HIT, -1),
    ("hard", 12, Rank.FOUR, Action.HIT, 0),
    ("hard", 12, Rank.FIVE, Action.HIT, -2),
    ("hard", 12, Rank.SIX, Action.HIT, -1),
    ("hard", 13, Rank.THREE, Action.HIT, -2),
]

def test_insurance_index_is_the_first_illustrious_play():
    # Published: insure at TC +3. The exact crossing for a full six-deck
    # pool is where tens are a third of the unseen cards: 40*(311/288 - 1).
    assert insurance_index(Rules()) == pytest.approx(40 * (311 / 288 - 1))
    assert insurance_index(Rules()) == pytest.approx(3, abs=1)


def test_insurance_index_moves_with_pool_size():
    # The dealer's ace is a bigger share of a small pool, so fewer decks
    # need less count to make insurance pay.
    assert insurance_index(Rules(), decks_remaining=1.0) < insurance_index(Rules())


# The "Fab 4" surrender indexes, same game with late surrender.
FAB_4 = [
    ("hard", 14, Rank.TEN, 3),
    ("hard", 15, Rank.TEN, 0),
    ("hard", 15, Rank.NINE, 2),
    ("hard", 15, Rank.ACE, 1),
]


@pytest.mark.slow
@pytest.mark.parametrize("kind,total,upcard,action,published", ILLUSTRIOUS_18,
                         ids=[f"{k} {t} v {u.name}" for k, t, u, _, _ in ILLUSTRIOUS_18])
def test_illustrious_18(kind, total, upcard, action, published):
    """Published indexes come from simulation and are rounded to whole
    counts, so the derived crossing must land within one of them."""
    deviations = cell_deviations(kind, total, upcard, NO_SURRENDER_S17, range(-4, 8))
    (match,) = [d for d in deviations if d.action is action]
    assert match.index == pytest.approx(published, abs=1)


@pytest.mark.slow
@pytest.mark.parametrize("kind,total,upcard,published", FAB_4,
                         ids=[f"{k} {t} v {u.name}" for k, t, u, _ in FAB_4])
def test_fab_4_surrenders(kind, total, upcard, published):
    rules = Rules(dealer_hits_soft_17=False, late_surrender=True)
    deviations = cell_deviations(kind, total, upcard, rules, range(-4, 8))
    surrender_from = [
        d.index for d in deviations
        if (d.action is Action.SURRENDER)            # surrender above the index
        or (d.basic_action is Action.SURRENDER)      # or basic, given up below it
    ]
    assert len(surrender_from) == 1
    assert surrender_from[0] == pytest.approx(published, abs=1)
