"""Starting hands ranked by EV (``strategy/ranking.py``).

Everything here reads the golden chart, so nothing is priced. The strongest
check is the house edge: weighted by how often each hand is played, the
ranking plus the naturals must add up to the game's published figure.
That only works if every share is the right probability, which a wrong
weighting (forgetting card removal, dealer blackjacks, a hand counted
twice) would break by far more than the tolerance. The probabilities of
the naturals are worked out here by hand, not taken from the module.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bjlab import Action, Rank, Rules
from bjlab.strategy import StrategyChart, rank_hands, render_ranking

GOLDEN = Path(__file__).parent / "data" / "basic_6d_h17_das_ls.json"

# Six decks: 312 cards, 24 aces, 96 tens.
N, ACES, TENS = 312, 24, 96
P_NATURAL = 2 * ACES * TENS / (N * (N - 1))  # yours, or (by symmetry) the dealer's
P_BOTH_NATURALS = 4 * ACES * TENS * (ACES - 1) * (TENS - 1) / (N * (N - 1) * (N - 2) * (N - 3))


@pytest.fixture(scope="module")
def golden():
    return StrategyChart.from_dict(json.loads(GOLDEN.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def ranking(golden):
    return rank_hands(golden)


def test_rows_are_the_hands_you_can_be_dealt(ranking):
    rows = {(row.kind, row.total) for row in ranking.rows}
    assert rows == (
        {("hard", total) for total in range(5, 20)}       # 2,3 .. T,9; T,T is a pair
        | {("soft", total) for total in range(13, 21)}    # A,2 .. A,9
        | {("pair", rank) for rank in range(1, 11)}
    )
    assert len(ranking.cells) == len(rows) * len(Rank)


def test_both_rankings_run_best_first(ranking):
    for entries in (ranking.rows, ranking.cells):
        evs = [entry.ev for entry in entries]
        assert evs == sorted(evs, reverse=True)


def test_each_cell_is_the_charts_play_and_ev(golden, ranking):
    for cell in ranking.cells:
        assert cell.action is golden.table[cell.key]
        assert cell.ev == golden.evs[cell.key].optimal_ev


def test_a_row_is_its_cells_averaged_by_share(ranking):
    for row in ranking.rows:
        cells = [c for c in ranking.cells if c.key[:2] == (row.kind, row.total)]
        share = sum(c.share for c in cells)
        assert row.share == pytest.approx(share)
        assert row.ev == pytest.approx(sum(c.share * c.ev for c in cells) / share)


def test_every_round_without_a_natural_is_counted_once(ranking):
    # Peek game: you play exactly the rounds in which neither side has a natural.
    no_natural = 1 - 2 * P_NATURAL + P_BOTH_NATURALS
    assert sum(c.share for c in ranking.cells) == pytest.approx(no_natural)
    assert sum(r.share for r in ranking.rows) == pytest.approx(no_natural)


def test_without_a_hole_card_you_play_against_dealer_blackjacks_too(golden):
    # The golden chart's EVs under no-peek rules: only the weights change.
    chart = replace(golden, rules=replace(golden.rules, peek=False))
    ranking = rank_hands(chart)
    assert sum(c.share for c in ranking.cells) == pytest.approx(1 - P_NATURAL)
    # The cell EVs settle against the dealer's blackjack themselves, so
    # only your own natural is added.
    played = sum(c.share * c.ev for c in ranking.cells)
    assert ranking.ev_per_round == pytest.approx(
        played + 1.5 * (P_NATURAL - P_BOTH_NATURALS)
    )


def test_card_removal_reaches_the_shares(ranking):
    # T,T v T takes three tens out of 96; 2,2 v 2 takes three deuces out of 24.
    share = {c.key: c.share for c in ranking.cells}
    tens = (TENS / N) * (TENS - 1) * (TENS - 2) / ((N - 1) * (N - 2))
    q = ACES / (N - 3)  # the hole card is an ace: dealer blackjack, never played
    assert share[("pair", 10, Rank.TEN)] == pytest.approx(tens * (1 - q))
    deuces = (ACES / N) * (ACES - 1) * (ACES - 2) / ((N - 1) * (N - 2))
    assert share[("pair", 2, Rank.TWO)] == pytest.approx(deuces)


def test_the_familiar_order(ranking):
    order = [(row.kind, row.total) for row in ranking.rows]
    assert order[:2] == [("pair", 10), ("soft", 20)]      # T,T and A,9
    assert order[-1] == ("hard", 16)                      # the worst hand in the game
    stiffs = [order.index(("hard", total)) for total in range(12, 17)]
    assert stiffs == sorted(stiffs)                        # 12 > 13 > ... > 16
    assert order.index(("hard", 11)) < order.index(("hard", 10)) < order.index(("hard", 9))

    worst = ranking.cells[-1]
    assert worst.action is Action.SURRENDER and worst.ev == -0.5


def test_the_ranking_adds_up_to_the_house_edge(golden, ranking):
    # Back in the naturals: yours pays 3:2 unless the dealer has one too
    # (a push), and the dealer's takes every hand that is not one.
    played = sum(c.share * c.ev for c in ranking.cells)
    ev = (
        played
        + golden.rules.bj_payout_multiplier * (P_NATURAL - P_BOTH_NATURALS)
        - (P_NATURAL - P_BOTH_NATURALS)
    )
    assert ranking.ev_per_round == pytest.approx(ev)
    # Published for six decks, H17, DAS, late surrender: about 0.5-0.6%.
    # The Layer 3 sim measures -0.56% +/- 0.04% over 10M rounds.
    assert -0.006 < ranking.ev_per_round < -0.005


def test_a_chart_without_evs_cannot_be_ranked(golden):
    with pytest.raises(ValueError, match="EVs"):
        rank_hands(StrategyChart(rules=Rules(), table=golden.table))


def test_to_dict_is_json_with_both_rankings(ranking):
    payload = json.loads(json.dumps(ranking.to_dict()))
    assert payload["rules"] == Rules().to_dict()
    assert payload["ev_per_round"] == ranking.ev_per_round
    assert payload["rows"][0] == {
        "kind": "pair", "total": 10, "ev": ranking.rows[0].ev, "share": ranking.rows[0].share,
    }
    first = payload["cells"][0]
    assert (first["kind"], first["total"], first["upcard"], first["action"]) == (
        "soft", 20, 8, "STAND",
    )
    assert len(payload["cells"]) == len(ranking.cells)


def test_render_ranking(ranking):
    by_hand = render_ranking(ranking).splitlines()
    assert by_hand[0].startswith("Starting hands ranked by EV -- 6 decks, H17")
    assert by_hand[3].split()[:2] == ["1", "T,T"]
    assert "conditional on no dealer blackjack" in " ".join(by_hand)
    assert "EV -0.526% per round" in " ".join(by_hand)
    assert "a 0.526% house edge" in " ".join(by_hand)

    by_upcard = render_ranking(ranking, by_upcard=True).splitlines()
    assert by_upcard[3].split()[:4] == ["1", "A,9", "8", "stand"]
    assert any(line.split()[1:5] == ["Hard", "16", "T", "surrender"] for line in by_upcard)
    assert max(len(line) for line in by_hand + by_upcard) <= 80
