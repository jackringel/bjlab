"""Deck compositions: what is left to be dealt.

Layer 1 conditions its exact math on a ``Composition``; Layer 2 derives
deviations by re-running Layer 1 under count-shifted compositions (see
``bjlab.core.counting.composition_for_true_count``); Layer 3 deals from a
``Shoe``, a shuffled physical shoe with a cut card.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable

from .rules import Rules
from .types import Rank

CARDS_PER_DECK = 52

# Per 52-card deck: four of each rank ACE..NINE, sixteen ten-valued cards.
_PER_DECK = {rank: (16 if rank is Rank.TEN else 4) for rank in Rank}


def remove_one(counts: tuple[float, ...], index: int) -> tuple[float, ...]:
    """Deal one card of ``Rank(index + 1)`` out of a raw counts tuple.

    ``Composition.remove`` is the API; this is the same operation on the
    bare tuple, for the Layer 1 recursions, which visit enough nodes that
    constructing and re-validating a ``Composition`` per node shows up in
    profiles. Keeping one definition of the arithmetic keeps the two paths
    honest.

    A count below 1 clamps to zero instead of going negative. That cannot
    happen to a real shoe -- ``Composition.remove`` refuses to deal a rank
    that is already gone -- but an *expected* composition (Layer 2's
    count-conditioned prior) holds fractional counts, and there a rank with
    less than one card left still has positive draw probability. Clamping
    keeps every derived probability inside [0, 1].
    """
    n = counts[index]
    return counts[:index] + ((n - 1) if n >= 1 else 0.0,) + counts[index + 1:]


@dataclass(frozen=True, slots=True)
class Composition:
    """Immutable multiset of undealt cards, counted per ``Rank``.

    ``counts[i]`` is the number of remaining cards of ``Rank(i + 1)``
    (index 0 = aces, index 9 = ten-valued cards).

    Counts are usually whole cards, but they may be fractional: Layer 2
    prices strategy against the *expected* composition at a given true
    count, which is a measure over ranks rather than a physical multiset.
    Everything here -- draw probabilities, removals, decks remaining -- is
    defined the same way either way.
    """

    counts: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.counts) != len(Rank):
            raise ValueError(f"counts must have {len(Rank)} entries, got {len(self.counts)}")
        if any(c < 0 for c in self.counts):
            raise ValueError("counts must be non-negative")

    @staticmethod
    def from_decks(n_decks: int) -> "Composition":
        """Fresh shoe of ``n_decks`` 52-card decks."""
        if n_decks < 1:
            raise ValueError("n_decks must be >= 1")
        return Composition(tuple(_PER_DECK[r] * n_decks for r in Rank))

    @property
    def total(self) -> float:
        """Number of undealt cards."""
        return sum(self.counts)

    @property
    def decks_remaining(self) -> float:
        """Exact decks remaining (total / 52), no rounding."""
        return self.total / CARDS_PER_DECK

    def count(self, rank: Rank) -> float:
        return self.counts[rank - 1]

    def p(self, rank: Rank) -> float:
        """Probability that the next card dealt is ``rank``."""
        total = self.total
        if total == 0:
            raise ValueError("cannot draw from an empty composition")
        return self.count(rank) / total

    def probabilities(self) -> dict[Rank, float]:
        """Draw probability of every rank; values sum to 1."""
        return {r: self.p(r) for r in Rank}

    def remove(self, rank: Rank) -> "Composition":
        """New composition with one card of ``rank`` dealt out."""
        if self.count(rank) <= 0:
            raise ValueError(f"no {rank.name} left to remove")
        return Composition(remove_one(self.counts, rank - 1))


class ShoeExhausted(Exception):
    """Raised when a round needs a card and the shoe has none left.

    Cannot happen at realistic penetrations; the sim treats it as a
    misdeal (the round is voided and the shoe reshuffled).
    """


class Shoe:
    """Mutable dealing shoe for Layer 3 simulation.

    Holds ``rules.n_decks`` shuffled decks and deals them in order. The cut
    card sits at ``rules.penetration`` of the way through: once it has been
    reached, ``needs_shuffle`` turns true and the dealer reshuffles before
    the next round (the round in progress is always finished first).

    The shoe deals cards; it does not count them. Counting is something the
    *player* does with the cards they see, so it lives in ``bjlab.sim``.
    Nothing below Layer 3 should ever need a ``Shoe`` -- the exact layers
    reason about ``Composition``s instead.
    """

    def __init__(self, rules: Rules, seed: int | None = None) -> None:
        self.rules = rules
        self._rng = random.Random(seed)
        self._fresh = [rank for rank in Rank for _ in range(int(_PER_DECK[rank]) * rules.n_decks)]
        self._cut = round(rules.penetration * len(self._fresh))
        self.shuffle()

    @staticmethod
    def stacked(rules: Rules, cards: Iterable[Rank]) -> "Shoe":
        """A shoe that deals exactly ``cards``, in order, before its first
        reshuffle. For setting up a specific round in tests."""
        shoe = Shoe(rules, seed=0)
        shoe._load(list(cards))
        return shoe

    def shuffle(self) -> None:
        """Gather every card and shuffle a full shoe."""
        cards = list(self._fresh)
        self._rng.shuffle(cards)
        self._load(cards)

    def deal(self) -> Rank:
        if self._next >= len(self._cards):
            raise ShoeExhausted("the shoe ran out of cards mid-round")
        card = self._cards[self._next]
        self._next += 1
        self._left[card - 1] -= 1
        return card

    @property
    def cards_left(self) -> int:
        return len(self._cards) - self._next

    @property
    def needs_shuffle(self) -> bool:
        """True once the cut card has come out."""
        return self._next >= self._cut

    @property
    def composition(self) -> Composition:
        """What is still undealt, as a ``Composition``."""
        return Composition(tuple(self._left))

    def _load(self, cards: list[Rank]) -> None:
        self._cards = cards
        self._next = 0
        self._left = [0] * len(Rank)
        for card in cards:
            self._left[card - 1] += 1
