"""Insurance: the side bet that the dealer's ace has a ten underneath.

Insurance is offered when the upcard is an ace, costs up to half the
initial bet, and pays 2:1 if the hole card is a ten. Per unit insured:

    EV = 2 * P(ten) - (1 - P(ten)) = 3 * P(ten) - 1

so it is a good bet exactly when more than a third of the unseen cards
are tens. Off the top of a six-deck shoe P(ten) = 96/311 and the bet loses
7.4% -- but it is the most count-sensitive decision in the game, which is
why it heads the Illustrious 18.

Taking "even money" on a blackjack is the same bet: insuring a natural
locks in +1 whatever the hole card is.
"""

from __future__ import annotations

from ..core import Composition, Rank


def insurance_ev(composition: Composition) -> float:
    """EV of insurance per unit insured.

    ``composition`` is what the player has not seen -- with the dealer's
    ace (and any other visible cards) removed, the hole card still in.
    """
    return 3.0 * composition.p(Rank.TEN) - 1.0
