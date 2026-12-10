"""Headline session numbers from sim output + a spread + table speed."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .betting import BetSpread
from .risk import n0, risk_of_ruin

if TYPE_CHECKING:
    from ..sim import SimResult


@dataclass(frozen=True)
class SessionStats:
    """Everything Layer 4 reports, in the bankroll's currency units.

    "Per round" means per round *observed*: a round the spread sits out
    (wager 0) still takes time at the table and counts here. ``n0_rounds``
    is infinite, and ``risk_of_ruin`` 1, for a spread with no edge.
    """

    ev_per_round: float
    var_per_round: float
    average_bet: float
    ev_per_hour: float
    std_per_hour: float
    n0_rounds: float
    risk_of_ruin: float
    rounds_per_hour: float

    @property
    def std_per_round(self) -> float:
        return math.sqrt(self.var_per_round)

    @property
    def advantage(self) -> float:
        """EV as a share of the average wager -- the "player edge"."""
        return self.ev_per_round / self.average_bet

    @property
    def n0_hours(self) -> float:
        return self.n0_rounds / self.rounds_per_hour


def typical_rounds_per_hour(players: int) -> float:
    """A rule-of-thumb table speed for ``players`` seats:

        rounds_per_hour = 420 / (players + 1)

    i.e. the dealer gets through about 420 hands an hour, the dealer's own
    hand included. That reproduces the commonly quoted speed table -- 209
    rounds an hour heads-up, 139 with two players, down to 52 at a full
    table of seven -- to within a round. Real tables vary a lot (dealer,
    shuffle machine, chatty players), so a measured speed beats this.
    """
    if players < 1:
        raise ValueError("players must be at least 1")
    return 420.0 / (players + 1)


def derive_session_stats(
    sim: "SimResult",
    spread: BetSpread,
    *,
    bankroll: float,
    rounds_per_hour: float = 100.0,
) -> SessionStats:
    """Combine per-count sim stats with a bet spread and speed.

    With f(tc) the count frequencies, b(tc) the spread's wagers, and
    mu(tc)/var(tc) the per-unit round stats from the sim, a round's result
    is b(tc) times a one-unit result, so:

        ev_per_round  = sum_tc f(tc) * b(tc) * mu(tc)
        var_per_round = sum_tc f(tc) * b(tc)^2 * var(tc)              (within counts)
                      + sum_tc f(tc) * (b(tc) * mu(tc) - ev_per_round)^2   (between)
        ev_per_hour   = ev_per_round * rounds_per_hour
        std_per_hour  = sqrt(var_per_round * rounds_per_hour)

    The variance is the law of total variance across counts; the
    between-counts term is tiny next to the within-counts one, but it is
    there. ``n0`` and ``risk_of_ruin`` then come from
    ``bjlab.session.risk``, treating rounds as independent draws from this
    mixture (the standard approximation; consecutive rounds in one shoe
    are correlated through the count).

    ``rounds_per_hour`` is the knob for crew size and table speed;
    ``typical_rounds_per_hour`` gives a rule-of-thumb value per table size
    (about 200 heads-up, about 50 at a full table).
    """
    if bankroll <= 0 or rounds_per_hour <= 0:
        raise ValueError("bankroll and rounds_per_hour must be positive")
    wagers = [(b, spread.bet_for(b.true_count)) for b in sim.buckets]
    total_frequency = sim.total_frequency

    ev = sum(b.frequency * bet * b.ev_per_round for b, bet in wagers) / total_frequency
    within = sum(b.frequency * bet**2 * b.var_per_round for b, bet in wagers)
    between = sum(b.frequency * (bet * b.ev_per_round - ev) ** 2 for b, bet in wagers)
    var = (within + between) / total_frequency
    if var <= 0:
        raise ValueError("this spread never bets")
    average_bet = sum(b.frequency * bet for b, bet in wagers) / total_frequency

    return SessionStats(
        ev_per_round=ev,
        var_per_round=var,
        average_bet=average_bet,
        ev_per_hour=ev * rounds_per_hour,
        std_per_hour=math.sqrt(var * rounds_per_hour),
        n0_rounds=n0(ev, var) if ev > 0 else math.inf,
        risk_of_ruin=risk_of_ruin(bankroll, ev, var),
        rounds_per_hour=rounds_per_hour,
    )
