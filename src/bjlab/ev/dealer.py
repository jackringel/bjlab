"""Dealer-side probabilities.

Every player action ultimately resolves against one distribution: the
dealer's final outcome given the upcard, the remaining composition, and the
rules (H17 vs. S17; peek conditioning).

Nothing here is simulated. The dealer has no choices -- draw to 17, stand --
so the set of hands the dealer can finish with is a finite tree and its
outcome probabilities are an exact recursion over that tree, with each
branch removing the card it drew.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from ..core import Composition, Rank, Rules, advance_total, remove_one

# Outcome-vector layout inside the recursion: indices 0-4 are the standing
# totals 17-21, index 5 is a bust. Blackjack is settled by the first two
# cards, above the recursion, and so never appears in these vectors.
_N_OUTCOMES = 6
_BUST = 5
_BUST_VECTOR = tuple(1.0 if i == _BUST else 0.0 for i in range(_N_OUTCOMES))
_STAND_VECTORS = tuple(
    tuple(1.0 if i == total - 17 else 0.0 for i in range(_N_OUTCOMES))
    for total in range(17, 22)
)

# Layer 1's memos (here and in actions.py) are keyed by the cards left, so
# they are shared across every call in the process: the same (cards left,
# dealer total) state is reached by many draw orders, and by many different
# spots during a chart run.
#
# This is a ceiling, not a reservation. Pricing one hand fills ~60k entries
# (tens of MB) and stops; only a whole-chart run approaches the cap, and
# there the memory buys an order of magnitude of time -- a 6-deck chart
# needs ~1M live states, and capping below that sends it from under a
# minute to several. ``clear_caches()`` hands the memory back.
MEMO_SIZE = 1 << 20


@dataclass(frozen=True, slots=True)
class DealerDistribution:
    """P(dealer final outcome). Validated to sum to 1.

    ``p_21`` is a multi-card 21; a two-card ace-plus-ten is ``p_blackjack``
    (they pay out differently, so they are tracked separately). In a peek
    game, distributions conditioned on "no blackjack" have ``p_blackjack=0``.
    """

    p_17: float
    p_18: float
    p_19: float
    p_20: float
    p_21: float
    p_blackjack: float
    p_bust: float

    def __post_init__(self) -> None:
        probs = (self.p_17, self.p_18, self.p_19, self.p_20, self.p_21,
                 self.p_blackjack, self.p_bust)
        if any(p < 0 for p in probs):
            raise ValueError("probabilities must be non-negative")
        s = sum(probs)
        if abs(s - 1.0) > 1e-6:
            raise ValueError(f"probabilities must sum to 1, got {s}")

    @property
    def standing_totals(self) -> tuple[float, float, float, float, float]:
        """P(dealer stands on 17, 18, 19, 20, 21), blackjack excluded."""
        return (self.p_17, self.p_18, self.p_19, self.p_20, self.p_21)

    def p_total(self, total: int) -> float:
        """P(dealer stands on exactly ``total``), excluding blackjack."""
        if 17 <= total <= 21:
            return self.standing_totals[total - 17]
        raise ValueError(f"dealer standing totals are 17-21; got {total}")


@lru_cache(maxsize=MEMO_SIZE)
def dealer_distribution(
    upcard: Rank, composition: Composition, rules: Rules
) -> DealerDistribution:
    """Exact dealer outcome distribution for one upcard.

    ``composition`` is what is left to be dealt from the player's point of
    view: the upcard and every card the player can see must already be
    removed from it. The hole card is drawn from it, and then the dealer
    draws to 17.

    **Peek conditioning.** Where the house checks an ace or ten upcard for
    blackjack, the player only ever gets to act on hands where that check
    came back negative. So for a peek game this returns the distribution
    *conditioned on no dealer blackjack*: the rank that would complete the
    blackjack is dropped from the hole-card draw and the remaining ranks
    renormalised, and ``p_blackjack`` is 0. That conditioning is shared by
    every action, so it never changes which action is best -- it only puts
    the EVs in the frame the player actually faces. With ``rules.peek``
    false (European no-hole-card), the blackjack branch stays in and
    settling against it is the caller's job.

    Memoised on its arguments, so callers should feel free to ask for the
    same distribution repeatedly; ``clear_caches()`` releases the memory.
    """
    counts = composition.counts
    blocked = _peek_rules_out(upcard, rules)
    denominator = sum(counts) - (counts[blocked - 1] if blocked is not None else 0.0)
    if denominator <= 0:
        raise ValueError("no hole card can be dealt from this composition")

    outcomes = [0.0] * _N_OUTCOMES
    p_blackjack = 0.0
    for hole in Rank:
        n = counts[hole - 1]
        if n <= 0 or hole is blocked:
            continue
        p = n / denominator
        if _is_natural(upcard, hole):
            p_blackjack += p
            continue
        total, soft = advance_total(0, False, upcard)
        total, soft = advance_total(total, soft, hole)
        child = _outcomes(
            remove_one(counts, hole - 1), total, soft, rules.dealer_hits_soft_17
        )
        for i, p_child in enumerate(child):
            if p_child:
                outcomes[i] += p * p_child

    return DealerDistribution(
        p_17=outcomes[0],
        p_18=outcomes[1],
        p_19=outcomes[2],
        p_20=outcomes[3],
        p_21=outcomes[4],
        p_blackjack=p_blackjack,
        p_bust=outcomes[_BUST],
    )


def clear_caches() -> None:
    """Drop every memoised dealer result. Only affects memory, not answers."""
    dealer_distribution.cache_clear()
    _draw.cache_clear()


def _is_natural(a: Rank, b: Rank) -> bool:
    return (a is Rank.ACE and b is Rank.TEN) or (a is Rank.TEN and b is Rank.ACE)


def _peek_rules_out(upcard: Rank, rules: Rules) -> Rank | None:
    """The hole card the peek has already excluded, if any."""
    if not rules.peek:
        return None
    if upcard is Rank.ACE:
        return Rank.TEN
    if upcard is Rank.TEN:
        return Rank.ACE
    return None


def _outcomes(
    counts: tuple[float, ...], total: int, soft: bool, hits_soft_17: bool
) -> tuple[float, ...]:
    """P(each final outcome) for a dealer sitting on ``total``.

    The dealer draws until hard 17 or better -- 18 or better on a soft hand
    where the house hits soft 17. Hands that are already finished answer
    from a constant here rather than going through the memo below, which
    keeps roughly half of all states out of it.
    """
    if total > 21:
        return _BUST_VECTOR
    if total >= 18 or (total == 17 and not (soft and hits_soft_17)):
        return _STAND_VECTORS[total - 17]
    return _draw(counts, total, soft, hits_soft_17)


@lru_cache(maxsize=MEMO_SIZE)
def _draw(
    counts: tuple[float, ...], total: int, soft: bool, hits_soft_17: bool
) -> tuple[float, ...]:
    """P(each final outcome) for a dealer who must take another card.

    Averages the ten successors, weighted by the composition *at this
    node*; removing the drawn card before recursing is what makes this
    exact rather than an infinite-deck approximation.

    Takes the raw counts tuple rather than a ``Composition`` because this
    is the hottest loop in the package and the wrapper's construction and
    validation are a measurable share of it.
    """
    cards_left = sum(counts)
    outcomes = [0.0] * _N_OUTCOMES
    for index, n in enumerate(counts):
        if n <= 0:
            continue
        p = n / cards_left
        new_total, new_soft = advance_total(total, soft, index + 1)
        child = _outcomes(
            remove_one(counts, index), new_total, new_soft, hits_soft_17
        )
        for i, p_child in enumerate(child):
            if p_child:
                outcomes[i] += p * p_child
    return tuple(outcomes)
