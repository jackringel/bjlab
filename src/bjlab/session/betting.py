"""Bet spreads and Kelly sizing."""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from ..sim import SimResult


@dataclass(frozen=True)
class BetSpread:
    """Wager as a step function of the floored true count.

    ``bets`` maps true counts to wagers (currency or units -- just be
    consistent with the bankroll you pair it with). ``bet_for`` floors the
    exact true count, clamps it to the keyed range, and returns the entry at
    the largest key <= that count. A wager of 0 means sit out ("wong out").

    Example: ``BetSpread({0: 0, 1: 25, 2: 50, 4: 100})`` wongs out below
    TC 1, bets 25 at TC 1, 50 at TC 2-3, and 100 at TC 4+.
    """

    bets: Mapping[int, float]

    def __post_init__(self) -> None:
        if not self.bets:
            raise ValueError("bets must not be empty")
        if any(b < 0 for b in self.bets.values()):
            raise ValueError("wagers must be non-negative")

    def bet_for(self, true_count: float) -> float:
        keys = sorted(self.bets)
        tc = max(keys[0], min(math.floor(true_count), keys[-1]))
        return self.bets[keys[bisect_right(keys, tc) - 1]]


def kelly_fraction(ev_per_unit: float, var_per_unit: float) -> float:
    """Full-Kelly fraction of bankroll to wager on one round:

        f* = EV / Var    (mean over variance, both per unit wagered)

    This is the first-order optimum of expected log-bankroll growth, valid
    for the small edges blackjack offers (exact Kelly maximizes
    E[log(1 + f*X)]; for |X| outcomes concentrated near +/-1 and small EV,
    f* = mu/sigma^2 is the standard approximation). Negative-EV spots
    return 0.0 -- never bet a negative edge.
    """
    if var_per_unit <= 0:
        raise ValueError("variance must be positive")
    return max(0.0, ev_per_unit / var_per_unit)


def optimal_spread(
    sim: "SimResult",
    bankroll: float,
    *,
    unit: float,
    min_bet: float | None = None,
    max_bet: float | None = None,
    fractional_kelly: float = 1.0,
    wong_out: bool = False,
    min_rounds: int = 10_000,
) -> BetSpread:
    """Derive a bet spread from sim results and a bankroll.

    Per true count, the Kelly bet is

        wager(tc) = fractional_kelly * bankroll * kelly_fraction(ev(tc), var(tc))

    and then the table gets its say:

    - it is rounded *down* to a multiple of ``unit`` (the betting
      increment -- chips come in denominations);
    - it is at least ``min_bet`` (the table minimum; default ``unit``) and
      at most ``max_bet`` (the table maximum, or your own cap -- a 1-12
      spread off a 25 minimum is ``max_bet=300``);
    - at a negative-EV count it is ``min_bet``, or 0 if ``wong_out`` (sit
      those rounds out).

    Two guards against Monte Carlo noise, which is real: a count seen in
    1% of a million rounds has an EV standard error near 1% -- the size of
    the edge itself.

    - Counts with fewer than ``min_rounds`` samples get no entry of their
      own; ``BetSpread`` clamps them to the nearest count that has one,
      so the extremes are bet like the last count the sim measured well.
    - The ramp never goes down as the count goes up. More rounds is the
      real fix; this keeps a noisy dip from producing a spread no counter
      would play.

    Fractional Kelly < 1 trades growth for drawdown protection. Half Kelly
    is the usual choice: halving every bet quarters the variance and keeps
    three quarters of the growth rate, and the fixed-spread risk of ruin
    drops from exp(-2) ~ 13.5% at full Kelly to exp(-4) ~ 1.8%.
    """
    if bankroll <= 0 or unit <= 0:
        raise ValueError("bankroll and unit must be positive")
    if not 0 < fractional_kelly <= 1:
        raise ValueError("fractional_kelly must be in (0, 1]")
    floor = unit if min_bet is None else min_bet
    if max_bet is not None and max_bet < floor:
        raise ValueError("max_bet is below the minimum bet")

    trusted = [
        b for b in sorted(sim.buckets, key=lambda b: b.true_count)
        if b.n_rounds >= min_rounds and b.var_per_round > 0
    ]
    if not trusted:
        raise ValueError("no true count has enough rounds; run a longer sim")

    bets: dict[int, float] = {}
    ramp = 0.0
    for bucket in trusted:
        if bucket.ev_per_round <= 0:
            wager = 0.0 if wong_out else floor
        else:
            kelly = fractional_kelly * bankroll * kelly_fraction(
                bucket.ev_per_round, bucket.var_per_round
            )
            wager = max(floor, math.floor(kelly / unit) * unit)
        if max_bet is not None:
            wager = min(wager, max_bet)
        ramp = max(ramp, wager)
        bets[bucket.true_count] = ramp
    if ramp == 0:
        raise ValueError(
            "no well-sampled true count shows an edge, so a wong-out spread "
            "never bets; run a longer sim"
        )
    return BetSpread(bets)
