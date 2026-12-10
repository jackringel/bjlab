import math

import pytest

from bjlab import Rules
from bjlab.session import (
    BetSpread,
    derive_session_stats,
    kelly_fraction,
    n0,
    optimal_spread,
    risk_of_ruin,
    typical_rounds_per_hour,
)
from bjlab.sim import SimConfig, SimResult, TrueCountBucket


def test_kelly_fraction():
    assert kelly_fraction(0.01, 1.3) == pytest.approx(0.01 / 1.3)
    assert kelly_fraction(-0.005, 1.3) == 0.0  # never bet a negative edge
    with pytest.raises(ValueError):
        kelly_fraction(0.01, 0)


def test_risk_of_ruin_closed_form():
    # exp(-2 * ev * B / var): ev=1, B=1000, var=2000 -> exp(-1)
    assert risk_of_ruin(1000, 1, 2000) == pytest.approx(math.exp(-1))


def test_risk_of_ruin_edges():
    assert risk_of_ruin(0, 1, 1) == 1.0
    assert risk_of_ruin(1000, 0, 1) == 1.0
    assert risk_of_ruin(1000, -1, 1) == 1.0
    with pytest.raises(ValueError):
        risk_of_ruin(1000, 1, 0)


def test_risk_of_ruin_monotone_in_bankroll():
    assert risk_of_ruin(10_000, 5, 13_000) < risk_of_ruin(5_000, 5, 13_000)


def test_n0():
    assert n0(1, 100) == 100
    assert n0(0.005, 1.3) == pytest.approx(1.3 / 0.005**2)
    with pytest.raises(ValueError):
        n0(0, 1)
    with pytest.raises(ValueError):
        n0(1, 0)


def test_bet_spread_step_function():
    spread = BetSpread({0: 0, 1: 25, 2: 50, 4: 100})
    assert spread.bet_for(-3) == 0      # clamped below
    assert spread.bet_for(0.9) == 0     # floors to 0
    assert spread.bet_for(1.0) == 25
    assert spread.bet_for(1.9) == 25
    assert spread.bet_for(2.0) == 50
    assert spread.bet_for(3.7) == 50    # no key at 3 -> largest key <= 3
    assert spread.bet_for(4.0) == 100
    assert spread.bet_for(10) == 100    # clamped above


def test_bet_spread_validation():
    with pytest.raises(ValueError):
        BetSpread({})
    with pytest.raises(ValueError):
        BetSpread({1: -5})


# --------------------------------------------------------------------------
# Session stats and Kelly spreads, from a hand-made sim result
# --------------------------------------------------------------------------


def fake_sim(*buckets) -> SimResult:
    """Buckets as (true count, frequency, ev, var, n_rounds)."""
    return SimResult(
        config=SimConfig(Rules(), n_rounds=1_000_000, seed=0),
        buckets=tuple(TrueCountBucket(*b) for b in buckets),
    )


SIM = fake_sim(
    (-1, 0.3, -0.010, 1.30, 300_000),
    (0, 0.4, -0.005, 1.30, 400_000),
    (1, 0.2, +0.000, 1.30, 200_000),
    (2, 0.1, +0.010, 1.25, 100_000),
)


def test_flat_bet_session_is_the_sim_scaled():
    stats = derive_session_stats(SIM, BetSpread({0: 10}), bankroll=1_000)
    flat_ev = 0.3 * -0.010 + 0.4 * -0.005 + 0.1 * 0.010
    assert stats.ev_per_round == pytest.approx(10 * flat_ev)
    assert stats.average_bet == 10
    assert stats.advantage == pytest.approx(flat_ev)
    assert stats.n0_rounds == math.inf and stats.risk_of_ruin == 1.0


def test_spread_session_by_hand():
    spread = BetSpread({0: 0, 1: 10, 2: 40})  # wong out below TC 1
    stats = derive_session_stats(SIM, spread, bankroll=10_000, rounds_per_hour=100)

    ev = 0.1 * 40 * 0.010  # TC 1 bets but has no edge
    within = 0.2 * 10**2 * 1.30 + 0.1 * 40**2 * 1.25
    between = 0.7 * ev**2 + 0.2 * ev**2 + 0.1 * (0.4 - ev) ** 2
    assert stats.ev_per_round == pytest.approx(ev)
    assert stats.var_per_round == pytest.approx(within + between)
    assert stats.average_bet == pytest.approx(0.2 * 10 + 0.1 * 40)
    assert stats.ev_per_hour == pytest.approx(100 * ev)
    assert stats.std_per_hour == pytest.approx(math.sqrt(100 * (within + between)))
    assert stats.n0_rounds == pytest.approx(n0(ev, within + between))
    assert stats.n0_hours == pytest.approx(stats.n0_rounds / 100)
    assert stats.risk_of_ruin == pytest.approx(risk_of_ruin(10_000, ev, within + between))


def test_session_stats_reject_a_spread_that_never_bets():
    with pytest.raises(ValueError):
        derive_session_stats(SIM, BetSpread({0: 0}), bankroll=1_000)


def test_kelly_spread_bets_the_edge():
    spread = optimal_spread(SIM, 10_000, unit=5)
    # TC 2: 10_000 * 0.010 / 1.25 = 80. Everything else has no edge: minimum.
    assert spread.bets == {-1: 5, 0: 5, 1: 5, 2: 80}


def test_kelly_spread_respects_the_table():
    spread = optimal_spread(
        SIM, 10_000, unit=25, min_bet=25, max_bet=50, fractional_kelly=0.5, wong_out=True
    )
    # Half Kelly at TC 2 is 40, rounded down to a 25 chip -> table minimum.
    assert spread.bets == {-1: 0, 0: 0, 1: 0, 2: 25}
    capped = optimal_spread(SIM, 100_000, unit=25, max_bet=300)
    assert capped.bets[2] == 300


def test_kelly_spread_ramp_never_drops():
    noisy = fake_sim(
        (1, 0.5, 0.010, 1.3, 500_000),
        (2, 0.3, 0.004, 1.3, 300_000),   # an unlucky sample
        (3, 0.2, 0.020, 1.3, 200_000),
    )
    bets = optimal_spread(noisy, 13_000, unit=10).bets
    assert bets[1] <= bets[2] <= bets[3]
    assert bets[2] == bets[1]


def test_kelly_spread_skips_thinly_sampled_counts():
    thin = fake_sim(
        (0, 0.99, 0.000, 1.3, 990_000),
        (9, 0.01, 0.300, 1.3, 50),       # one lucky handful of rounds
    )
    spread = optimal_spread(thin, 10_000, unit=10)
    assert 9 not in spread.bets and spread.bet_for(9) == 10


def test_kelly_spread_validation():
    with pytest.raises(ValueError):
        optimal_spread(SIM, 0, unit=5)
    with pytest.raises(ValueError):
        optimal_spread(SIM, 1_000, unit=5, fractional_kelly=1.5)
    with pytest.raises(ValueError):
        optimal_spread(SIM, 1_000, unit=5, min_bet=50, max_bet=25)
    with pytest.raises(ValueError):
        optimal_spread(SIM, 1_000, unit=5, min_rounds=10**9)
    losing = fake_sim((0, 1.0, -0.005, 1.3, 1_000_000))
    with pytest.raises(ValueError, match="edge"):
        optimal_spread(losing, 1_000, unit=5, wong_out=True)


def test_typical_rounds_per_hour():
    assert typical_rounds_per_hour(1) == 210
    assert round(typical_rounds_per_hour(7)) == 52
    with pytest.raises(ValueError):
        typical_rounds_per_hour(0)
