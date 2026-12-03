"""Dealing and settling one round, heads-up: one player seat, one dealer.

The order of events is the casino's:

    1. deal player, upcard, player, hole card
    2. insurance, if the upcard is an ace
    3. early surrender, if offered
    4. naturals: a player blackjack is paid (or pushes a dealer blackjack);
       in a peek game a dealer blackjack ends the round here
    5. the player plays out every hand, splits included
    6. the dealer reveals and draws to 17 (unless every hand is settled)
    7. settle

The result is the round's net win in units of the initial bet -- the same
unit as every EV in bjlab -- so a lost double is -2 and a surrender -0.5.

The rules mirror Layer 1's (``bjlab.ev``) so the sim plays the game the
charts were derived for: surrender is a flat -0.5; a two-card 21 made by
splitting is not a natural; and in a no-hole-card game (``peek=False``) a
dealer blackjack takes every stake on the table, doubles and splits
included.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..core import Action, DecisionContext, Hand, Rank, Rules, Shoe, advance_total
from .player import Counter, Player

INSURANCE_STAKE = 0.5  # insurance costs half the initial bet and pays 2:1


@dataclass(frozen=True)
class _FinishedHand:
    total: int        # best total; over 21 means bust
    wager: float      # 1, or 2 after doubling
    surrendered: bool = False


@dataclass
class _Seat:
    """The player's side of the table for one round."""

    splits: int = 0
    finished: list[_FinishedHand] = field(default_factory=list)


def play_round(shoe: Shoe, counter: Counter, player: Player, rules: Rules) -> float:
    """Deal, play and settle one round for a one-unit initial bet.

    ``counter`` is updated with every card the player sees, the hole card
    and the dealer's draws included, so it is ready for the next bet.
    """
    first, upcard, second, hole = shoe.deal(), shoe.deal(), shoe.deal(), shoe.deal()
    for card in (first, upcard, second):
        counter.see(card)
    hand = Hand((first, second))

    def true_count() -> float:
        # Mid-round, the hole card is still face down.
        return counter.true_count(shoe.cards_left + 1)

    dealer_blackjack = _is_natural(upcard, hole)
    net = 0.0

    # 2. Insurance: a side bet of half the stake that the hole card is a ten.
    if upcard is Rank.ACE and rules.insurance_offered and player.takes_insurance(true_count()):
        net += 2 * INSURANCE_STAKE if dealer_blackjack else -INSURANCE_STAKE

    # 3. Early surrender comes before the dealer checks for blackjack.
    if rules.early_surrender and not hand.is_blackjack:
        ctx = DecisionContext(hand, upcard, shoe.composition, rules)
        if player.decide(ctx, true_count()) is Action.SURRENDER:
            counter.see(hole)
            return net - 0.5

    # 4. Naturals.
    if hand.is_blackjack:
        counter.see(hole)
        return net + (0.0 if dealer_blackjack else rules.bj_payout_multiplier)
    if dealer_blackjack and rules.peek:
        counter.see(hole)
        return net - 1.0

    # 5. The player's turn.
    seat = _Seat()
    _play_hand(hand, upcard, shoe, counter, player, rules, seat, true_count)

    # 6. The dealer's turn.
    counter.see(hole)
    if dealer_blackjack:
        # Only reachable without a peek: every stake still on the table
        # loses (a surrender was already settled at -0.5).
        return net - sum(0.5 * h.wager if h.surrendered else h.wager for h in seat.finished)
    live = any(h.total <= 21 and not h.surrendered for h in seat.finished)
    dealer_total = _dealer_plays(upcard, hole, shoe, counter, rules) if live else 0

    # 7. Settle.
    return net + sum(_settle(h, dealer_total) for h in seat.finished)


def _play_hand(
    hand: Hand,
    upcard: Rank,
    shoe: Shoe,
    counter: Counter,
    player: Player,
    rules: Rules,
    seat: _Seat,
    true_count: Callable[[], float],
    *,
    is_split_hand: bool = False,
    is_split_aces: bool = False,
) -> None:
    """Play one hand to completion, recording it (or the hands it splits
    into) on ``seat``."""
    wager = 1.0
    while not hand.is_bust:
        ctx = DecisionContext(
            hand=hand,
            upcard=upcard,
            composition=shoe.composition,
            rules=rules,
            splits_so_far=seat.splits,
            is_split_hand=is_split_hand,
            is_split_aces=is_split_aces,
        )
        action = player.decide(ctx, true_count())

        if action is Action.STAND:
            break
        if action is Action.SURRENDER:
            seat.finished.append(_FinishedHand(hand.best_total, wager, surrendered=True))
            return
        if action is Action.SPLIT:
            seat.splits += 1
            pair = hand.cards[0]
            # Each half is dealt its second card when its turn comes.
            for _ in range(2):
                half = Hand((pair, _deal(shoe, counter)))
                _play_hand(
                    half, upcard, shoe, counter, player, rules, seat, true_count,
                    is_split_hand=True, is_split_aces=pair is Rank.ACE,
                )
            return

        hand = hand.add(_deal(shoe, counter))
        if action is Action.DOUBLE:
            wager = 2.0
            break
    seat.finished.append(_FinishedHand(hand.best_total, wager))


def _dealer_plays(upcard: Rank, hole: Rank, shoe: Shoe, counter: Counter, rules: Rules) -> int:
    """The dealer's final total: draw to 17, hitting soft 17 under H17."""
    total, soft = advance_total(0, False, upcard)
    total, soft = advance_total(total, soft, hole)
    while total < 17 or (total == 17 and soft and rules.dealer_hits_soft_17):
        total, soft = advance_total(total, soft, _deal(shoe, counter))
    return total


def _settle(hand: _FinishedHand, dealer_total: int) -> float:
    if hand.surrendered:
        return -0.5 * hand.wager
    if hand.total > 21:
        return -hand.wager
    if dealer_total > 21 or hand.total > dealer_total:
        return hand.wager
    if hand.total < dealer_total:
        return -hand.wager
    return 0.0


def _deal(shoe: Shoe, counter: Counter) -> Rank:
    """A face-up card: dealt and seen."""
    card = shoe.deal()
    counter.see(card)
    return card


def _is_natural(a: Rank, b: Rank) -> bool:
    return {a, b} == {Rank.ACE, Rank.TEN}
