"""Layer 1: exact EV of each action for one hand vs. one upcard.

The unit convention for the whole package is set here: **all EVs are in
units of the initial bet**. DOUBLE and SPLIT EVs already include the extra
stake (a coin-flip double has EV 0.0, not "0.0 per unit wagered"), so the
optimal action is always simply the max EV, and Layer 3/4 can multiply by
the wager without bookkeeping.

In a peek game every EV here is also conditional on the dealer not having
blackjack, because that is the only situation in which the player gets to
act. The conditioning is common to all actions, so it never changes which
one is best.

Nothing is simulated. Player states form a DAG -- each hit adds a card and
totals only grow -- so the EVs are a memoised recursion: price STAND
against the dealer outcome distribution, price HIT as the
composition-weighted EV of the optimal continuation from each successor
state, and so on, with card removal tracked at every node.
"""

from . import actions as _actions
from . import dealer as _dealer
from .actions import ActionEVs, action_evs
from .dealer import DealerDistribution, dealer_distribution
from .insurance import insurance_ev


def clear_caches() -> None:
    """Drop every Layer 1 memo.

    The recursions memoise aggressively and share their memos across calls;
    this releases that memory. Answers are unaffected -- they are pure
    functions of their inputs.
    """
    _dealer.clear_caches()
    _actions.clear_caches()


__all__ = [
    "ActionEVs",
    "action_evs",
    "DealerDistribution",
    "dealer_distribution",
    "insurance_ev",
    "clear_caches",
]
