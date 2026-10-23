"""Decision and game state.

``DecisionContext`` is the complete input to Layer 1: everything that
determines the EV of each action for one hand at one moment. ``GameState``
will be the Layer 3 engine's mutable table state.
"""

from __future__ import annotations

from dataclasses import dataclass

from .deck import Composition
from .hand import Hand
from .rules import Rules
from .types import Action, Rank

# Two-card hard totals each restricted double rule allows.
_DOUBLEABLE_TOTALS = {
    "NINE_TEN_ELEVEN": frozenset({9, 10, 11}),
    "TEN_ELEVEN": frozenset({10, 11}),
    "ELEVEN_ONLY": frozenset({11}),
}


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """One decision point, fully specified.

    Attributes:
        hand: The player's current hand.
        upcard: The dealer's exposed card.
        composition: Cards still undealt *from this decision's viewpoint*
            (i.e. with the hand's cards and the upcard already removed).
        rules: Table rules.
        splits_so_far: Splits already made by this seat this round.
        is_split_hand: This hand came from a split (gates DAS, resplits,
            surrender_after_split).
        is_split_aces: This hand is a split ace (gates hit_split_aces, RSA).
    """

    hand: Hand
    upcard: Rank
    composition: Composition
    rules: Rules
    splits_so_far: int = 0
    is_split_hand: bool = False
    is_split_aces: bool = False

    def available_actions(self) -> frozenset[Action]:
        """Legal actions in this spot.

        This is the single place the table rules turn into permissions; no
        chart and no EV function decides legality for itself.

        STAND is always offered, and is all a busted hand gets: it has
        nothing left to decide, and standing on it prices at -1. HIT and
        DOUBLE are withheld from a split ace that the house freezes after
        one card. DOUBLE additionally needs two cards, a total the
        ``double_rule`` permits, and ``das`` on a split hand. SPLIT needs a
        pair and room under ``max_hands_after_splits``, plus ``rsa`` to
        split aces a second time. SURRENDER needs two cards, a surrender
        rule, and ``surrender_after_split`` on a split hand.
        """
        if self.hand.is_bust:
            return frozenset({Action.STAND})
        two_cards = self.hand.n_cards == 2
        # Split aces are dealt one card each and are then done with, unless
        # the house lets them be played out.
        frozen_ace = self.is_split_aces and not self.rules.hit_split_aces

        actions = {Action.STAND}
        if not frozen_ace:
            actions.add(Action.HIT)
            if two_cards and self._may_double():
                actions.add(Action.DOUBLE)
        if self.hand.is_pair and self._may_split():
            actions.add(Action.SPLIT)
        if two_cards and self._may_surrender():
            actions.add(Action.SURRENDER)
        return frozenset(actions)

    def _may_double(self) -> bool:
        if self.is_split_hand and not self.rules.das:
            return False
        rule = self.rules.double_rule
        if rule == "ANY_TWO":
            return True
        # Restricted double rules are quoted as hard totals: at a table that
        # allows "9, 10 and 11 only", a soft 19 is not a doubleable 9.
        if self.hand.is_soft:
            return False
        return self.hand.hard_total in _DOUBLEABLE_TOTALS[rule]

    def _may_split(self) -> bool:
        hands_so_far = self.splits_so_far + 1
        if hands_so_far >= self.rules.max_hands_after_splits:
            return False
        # Splitting aces again is its own rule; splitting any other pair
        # again is governed only by the hand limit above.
        if self.is_split_aces and self.hand.pair_rank is Rank.ACE:
            return self.rules.rsa
        return True

    def _may_surrender(self) -> bool:
        if not (self.rules.late_surrender or self.rules.early_surrender):
            return False
        if self.is_split_hand and not self.rules.surrender_after_split:
            return False
        return True


class GameState:
    """Mutable round state for the Layer 3 engine. (Planned.)

    Will hold the shoe, each seat's hands and bets, the dealer's hand, and
    the running count. Deliberately unspecified until the engine exists --
    ``bjlab.sim`` owns its lifecycle and will define what it needs.
    """
