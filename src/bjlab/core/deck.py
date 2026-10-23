"""Deck compositions: what is left to be dealt.

Layer 1 conditions its exact math on a ``Composition``; Layer 2 derives
deviations by re-running Layer 2 under count-shifted compositions (see
``bjlab.core.counting.composition_for_true_count``); Layer 3 deals from a
``Shoe`` that owns a mutable composition plus penetration bookkeeping.
"""

from __future__ import annotations

from dataclasses import dataclass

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


class Shoe:
    """Mutable dealing shoe for Layer 3 simulation. (Planned.)

    Will own an RNG, deal cards by mutating an internal ``Composition``,
    track the running count and penetration, and reshuffle per ``Rules``.
    The Layer 3 engine (``bjlab.sim``) drives it; nothing below Layer 3
    should ever need one.
    """

    def __init__(self, rules, seed: int | None = None) -> None:
        raise NotImplementedError("Shoe is built alongside bjlab.sim (Layer 3)")
