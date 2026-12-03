"""Card counting: Hi-Lo tags, running/true counts, count-conditioned decks.

Convention: the true count is the running count divided by *exact* decks
remaining (52-card decks, no flooring). Flooring/truncation for bet ramps
and deviation indexes is applied by the consumer (``bjlab.session.BetSpread``
floors; deviation indexes compare against the exact value).
"""

from __future__ import annotations

from typing import Iterable

from .deck import Composition
from .rules import Rules
from .types import Rank

# Hi-Lo: 2-6 -> +1, 7-9 -> 0, ten-valued and aces -> -1. Balanced: the tags
# of a full deck sum to zero (5 ranks x 4 cards x +1 vs. 20 high cards x -1).
HILO_TAGS: dict[Rank, int] = {
    Rank.ACE: -1,
    Rank.TWO: +1,
    Rank.THREE: +1,
    Rank.FOUR: +1,
    Rank.FIVE: +1,
    Rank.SIX: +1,
    Rank.SEVEN: 0,
    Rank.EIGHT: 0,
    Rank.NINE: 0,
    Rank.TEN: -1,
}


def hilo_tag(rank: Rank) -> int:
    """Hi-Lo tag of one card."""
    return HILO_TAGS[rank]


def running_count(cards: Iterable[Rank]) -> int:
    """Hi-Lo running count of a sequence of seen cards."""
    return sum(HILO_TAGS[c] for c in cards)


def true_count(running: float, composition: Composition) -> float:
    """Running count per exact deck remaining."""
    decks = composition.decks_remaining
    if decks <= 0:
        raise ValueError("no cards remaining; true count is undefined")
    return running / decks


def composition_for_true_count(
    rules: Rules, tc: float, decks_remaining: float | None = None
) -> Composition:
    """Expected remaining composition given only a Hi-Lo true count.

    This is the prior Layer 2 re-derives strategy under to find deviations:
    "what is left in the shoe, on average, when the count says ``tc``?"

    The remaining cards' tags must sum to ``-tc`` per deck (the shoe is
    balanced, so whatever the seen cards counted, the unseen ones count the
    opposite). Low cards (+1) and high cards (-1) are equally numerous --
    twenty of each per deck -- so the least-assuming way to get there splits
    the imbalance evenly between them: every low rank loses ``tc/40`` of its
    fresh share and every high rank gains the same, while 7-9 (tag 0) are
    untouched. Per deck:

        2..6   4 * (1 - tc/40)      each
        7..9   4                    each
        ace    4 * (1 + tc/40)
        tens  16 * (1 + tc/40)

    which keeps 52 cards per deck and gives exactly the requested true
    count. (It is also the first-order maximum-entropy answer: tilting each
    rank's share by ``exp(lambda * tag)`` and linearising gives the same
    split.)

    ``decks_remaining`` sets the size of the pool -- the proportions do not
    depend on it, only how hard the player's own cards deplete it. It
    defaults to the whole shoe, so that TC 0 is *exactly* the fresh shoe
    basic strategy is derived at, and every deviation is purely a count
    effect. The counts come out fractional in general; ``Composition``
    allows that.
    """
    if abs(tc) >= 40:
        raise ValueError(f"no shoe can be at true count {tc}; |tc| must be < 40")
    decks = rules.n_decks if decks_remaining is None else decks_remaining
    if decks <= 0:
        raise ValueError("decks_remaining must be positive")

    scale_by_tag = {+1: 1 - tc / 40, 0: 1.0, -1: 1 + tc / 40}
    one_deck = Composition.from_decks(1)
    return Composition(tuple(
        one_deck.count(rank) * scale_by_tag[HILO_TAGS[rank]] * decks for rank in Rank
    ))
