import json
from pathlib import Path

import pytest

from bjlab import Action, Rank, Rules, Shoe
from bjlab.core import HILO_TAGS
from bjlab.sim import Counter, Player, SimConfig, SimResult, play_round, sim_key, simulate
from bjlab.store import InMemoryStore
from bjlab.strategy import Deviation, DeviationChart, StrategyChart

GOLDEN = Path(__file__).parent / "data" / "basic_6d_h17_das_ls.json"

A, T = Rank.ACE, Rank.TEN
R2, R3, R5, R6, R7, R8, R9 = (Rank(v) for v in (2, 3, 5, 6, 7, 8, 9))


@pytest.fixture(scope="module")
def chart() -> StrategyChart:
    return StrategyChart.from_dict(json.loads(GOLDEN.read_text(encoding="utf-8")))


def play(cards, chart, rules=Rules(), running=0, **player_kwargs):
    """Play one round from a stacked shoe dealt in casino order:
    player, upcard, player, hole, then draws in turn."""
    counter = Counter()
    counter.running = running
    player = Player(chart, **player_kwargs)
    shoe = Shoe.stacked(rules, cards)
    return play_round(shoe, counter, [player], rules), counter


# --------------------------------------------------------------------------
# One round, settled
# --------------------------------------------------------------------------

def test_player_blackjack_pays_three_to_two(chart):
    assert play([A, R6, T, R9], chart)[0] == 1.5


def test_blackjack_payout_follows_rules(chart):
    assert play([A, R6, T, R9], chart, Rules(blackjack_payout="6_TO_5"))[0] == 1.2


def test_blackjacks_push(chart):
    assert play([A, A, T, T], chart)[0] == 0.0


def test_dealer_blackjack_takes_the_bet_after_the_peek(chart):
    assert play([T, A, R7, T], chart)[0] == -1.0


def test_stand_and_win(chart):
    # 20 v dealer T,7.
    assert play([T, T, T, R7], chart)[0] == 1.0


def test_double_eleven(chart):
    # 5,6 v 6 doubles, catches a ten; dealer 6,T draws a 9 and busts.
    assert play([R5, R6, R6, T, T, R9], chart)[0] == 2.0


def test_late_surrender(chart):
    # Hard 16 v T surrenders (6-deck H17 LS).
    assert play([T, T, R6, R7], chart)[0] == -0.5


def test_split_eights(chart):
    # 8,8 v 6 splits; each 8 catches a ten and stands; dealer 6,T + T busts.
    assert play([R8, R6, R8, T, T, T, T], chart)[0] == 2.0


def test_split_aces_get_one_card_and_no_natural(chart):
    # A,A v 6 splits; A,T is 21 but paid even money; A,9 is 20. Dealer 6,T
    # draws a 2 for 18: both hands win one unit.
    assert play([A, R6, A, T, T, R9, R2], chart)[0] == 2.0


def test_no_hole_card_blackjack_takes_doubled_stake(chart):
    # Without a peek the 11 v A is doubled and played before the dealer's
    # blackjack is revealed, and the whole doubled stake is lost.
    assert play([R5, A, R6, T, T], chart, Rules(peek=False))[0] == -2.0


def test_early_surrender_beats_the_dealer_blackjack(chart):
    rules = Rules(late_surrender=False, early_surrender=True)
    assert play([T, T, R6, A], chart, rules)[0] == -0.5


def test_insurance_at_the_index(chart):
    # Dealer blackjack under an ace: the insured player breaks even.
    cards = [T, A, R9, T]
    assert play(cards, chart, running=100, insurance_index=3.0)[0] == 0.0
    assert play(cards, chart, running=0, insurance_index=3.0)[0] == -1.0
    # No blackjack: insurance loses half a unit, the 19 beats the dealer's 17.
    assert play([T, A, R9, R6, T], chart, running=100, insurance_index=3.0)[0] == 0.5


def test_deviation_overrides_the_chart(chart):
    stand_16 = DeviationChart(
        rules=Rules(),
        deviations=(Deviation(
            key=("hard", 16, T), index=0.0, direction="at_or_above",
            action=Action.STAND, basic_action=Action.SURRENDER,
        ),),
    )
    cards = [T, T, R6, R7]  # 16 v T, dealer makes 17
    assert play(cards, chart, running=-50, deviations=stand_16)[0] == -0.5
    assert play(cards, chart, running=+50, deviations=stand_16)[0] == -1.0


def test_counter_sees_every_card(chart):
    cards = [R5, R6, R6, T, T, R9]
    _, counter = play(cards, chart)
    assert counter.running == sum(HILO_TAGS[c] for c in cards)


def play_table(cards, chart, seats, you, rules=Rules()):
    """Like ``play``, at a table of ``seats`` basic-strategy players."""
    counter = Counter()
    shoe = Shoe.stacked(rules, cards)
    players = [Player(chart) for _ in range(seats)]
    return play_round(shoe, counter, players, rules, you=you), counter, shoe


def test_other_seats_are_dealt_first_and_counted(chart):
    # Seat 1 (T,6 v T) surrenders; you, in seat 2, stand on 20 v 17.
    cards = [T, T, T, R6, T, R7]
    result, counter, shoe = play_table(cards, chart, seats=2, you=1)
    assert result == 1.0
    assert counter.running == sum(HILO_TAGS[c] for c in cards)
    assert shoe.cards_left == 0


def test_dealer_draws_for_other_players_after_your_blackjack(chart):
    # You (seat 2) have a natural; seat 1 stands on 17, so the dealer's
    # 16 still draws -- and you count the card.
    cards = [T, A, R6, R7, T, T, R5]
    result, counter, shoe = play_table(cards, chart, seats=2, you=1)
    assert result == 1.5
    assert shoe.cards_left == 0
    assert counter.running == sum(HILO_TAGS[c] for c in cards)


def test_first_base_is_dealt_first(chart):
    # You, in seat 1, get the first and fourth cards (T,T); seat 2 gets
    # 9,9, which stands against a ten. Dealer T,7.
    cards = [T, R9, T, T, R9, R7]
    result, _, shoe = play_table(cards, chart, seats=2, you=0)
    assert result == 1.0 and shoe.cards_left == 0


def test_counter_true_count():
    counter = Counter()
    counter.running = 6
    assert counter.true_count(104) == 3.0


# --------------------------------------------------------------------------
# The engine
# --------------------------------------------------------------------------

def test_buckets_account_for_every_round(chart):
    result = simulate(SimConfig(Rules(), n_rounds=5_000, seed=1), chart)
    assert result.total_frequency == pytest.approx(1.0)
    assert sum(b.n_rounds for b in result.buckets) == 5_000
    counts = [b.true_count for b in result.buckets]
    assert counts == sorted(counts) and 0 in counts


def test_seeded_runs_reproduce(chart):
    config = SimConfig(Rules(), n_rounds=2_000, seed=42)
    assert simulate(config, chart) == simulate(config, chart)


def test_results_round_trip_and_cache(chart):
    store = InMemoryStore()
    config = SimConfig(Rules(), n_rounds=2_000, seed=3)
    first = simulate(config, chart, store=store)
    assert store.get(sim_key(config, chart, None)) is not None
    assert simulate(config, chart, store=store) == first
    assert SimResult.from_dict(first.to_dict()) == first


def test_sim_key_depends_on_the_charts(chart):
    config = SimConfig(Rules(), n_rounds=10, seed=1)
    empty = DeviationChart(rules=Rules(), deviations=())
    assert sim_key(config, chart, None) != sim_key(config, chart, empty)


def test_deep_penetration_voids_rounds_instead_of_crashing(chart):
    rules = Rules(n_decks=1, penetration=0.99)
    result = simulate(SimConfig(rules, n_rounds=3_000, seed=5), chart)
    assert sum(b.n_rounds for b in result.buckets) == 3_000


def test_sim_config_validation():
    with pytest.raises(ValueError):
        SimConfig(Rules(), n_rounds=0)
    for players, seat in ((0, None), (8, None), (3, 4), (3, 0)):
        with pytest.raises(ValueError):
            SimConfig(Rules(), players=players, seat=seat)
    assert SimConfig(Rules(), players=5).your_seat == 5   # third base by default
    assert SimConfig(Rules(), players=5, seat=1).your_seat == 1


def test_full_table_sim(chart):
    config = SimConfig(Rules(), n_rounds=3_000, seed=2, players=5, seat=3)
    result = simulate(config, chart)
    assert sum(b.n_rounds for b in result.buckets) == 3_000
    assert SimResult.from_dict(result.to_dict()) == result
    assert sim_key(config, chart, None) != sim_key(
        SimConfig(Rules(), n_rounds=3_000, seed=2), chart, None
    )


def test_old_saved_results_load_as_heads_up(chart):
    payload = simulate(SimConfig(Rules(), n_rounds=500, seed=1), chart).to_dict()
    del payload["players"], payload["seat"]
    assert SimResult.from_dict(payload).config.players == 1


@pytest.mark.slow
def test_other_players_do_not_change_your_flat_bet_edge(chart):
    # They take cards, but random ones: your edge off the top is the same.
    config = SimConfig(Rules(), n_rounds=1_000_000, seed=13, players=5)
    assert -0.0090 < simulate(config, chart).ev_per_round < -0.0020


@pytest.mark.slow
def test_flat_bet_matches_the_known_house_edge(chart):
    # 6-deck H17 DAS LS basic strategy: house edge about 0.5-0.6%. Two
    # million rounds put the standard error near 0.0008.
    result = simulate(SimConfig(Rules(), n_rounds=2_000_000, seed=11), chart)
    assert -0.0080 < result.ev_per_round < -0.0030
    overall_var = sum(b.frequency * b.var_per_round for b in result.buckets)
    assert 1.25 < overall_var < 1.40


@pytest.mark.slow
def test_the_count_predicts_the_edge(chart):
    result = simulate(SimConfig(Rules(), n_rounds=2_000_000, seed=12), chart)
    by_count = {b.true_count: b.ev_per_round for b in result.buckets}
    assert by_count[-3] < by_count[0] < by_count[3] < by_count[5]
    # Roughly half a percent per true count.
    assert 0.003 < (by_count[4] - by_count[0]) / 4 < 0.008
