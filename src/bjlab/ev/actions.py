"""Action EVs for a single decision point -- the heart of Layer 1.

Everything is priced by recursion against the dealer distribution, with
card removal tracked at every node:

    STAND      settle the hand's total against the dealer's outcomes
    HIT        one card, then play on optimally (hit or stand only)
    DOUBLE     one card, forced stand, doubled stake
    SPLIT      two hands, each dealt one card and played out
    SURRENDER  -0.5

Player states form a DAG -- a hit only ever adds a card, and totals only
grow -- so the recursion terminates and memoises cleanly. The memo keys are
``(total, soft, upcard, cards left, rules)``: once a hand can no longer
double or split, which particular cards made the total does not matter,
only the total, its softness, and what is left in the shoe.

All EVs are in units of the *initial* bet and, in a peek game, are
conditional on the dealer not having blackjack (see
``dealer.dealer_distribution``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache

from ..core import (
    Action,
    Composition,
    DecisionContext,
    Hand,
    Rank,
    Rules,
    advance_total,
    remove_one,
)
from ..store import Store
from .dealer import MEMO_SIZE, dealer_distribution


@dataclass(frozen=True, slots=True)
class ActionEVs:
    """EV of each action in units of the initial bet.

    ``None`` marks an action that is illegal in the spot being priced.
    DOUBLE and SPLIT include the extra stake in their EV.
    """

    stand: float | None = None
    hit: float | None = None
    double: float | None = None
    split: float | None = None
    surrender: float | None = None

    def as_dict(self) -> dict[Action, float]:
        """Legal actions only. Iteration order is declaration order, which
        also serves as the tie-break order for ``optimal``."""
        pairs = {
            Action.STAND: self.stand,
            Action.HIT: self.hit,
            Action.DOUBLE: self.double,
            Action.SPLIT: self.split,
            Action.SURRENDER: self.surrender,
        }
        return {a: ev for a, ev in pairs.items() if ev is not None}

    @property
    def optimal(self) -> Action:
        """The max-EV legal action."""
        d = self.as_dict()
        if not d:
            raise ValueError("no legal actions were priced")
        return max(d, key=d.__getitem__)

    @property
    def optimal_ev(self) -> float:
        return self.as_dict()[self.optimal]

    def to_dict(self) -> dict[str, float | None]:
        """JSON-ready payload for ``bjlab.store``."""
        return asdict(self)

    @staticmethod
    def from_dict(payload: dict[str, float | None]) -> "ActionEVs":
        return ActionEVs(**payload)


def action_evs(ctx: DecisionContext, store: Store | None = None) -> ActionEVs:
    """Price every legal action in ``ctx``.

    ``ctx.composition`` is what remains to be dealt as the player sees it,
    i.e. with the player's own cards and the dealer's upcard already
    removed. Illegal actions come back as ``None``; which ones are legal is
    ``ctx.available_actions()``'s call, never this function's.

    Pass a ``store`` to persist the answer across processes. Within one
    process the recursion is already memoised, so a store only pays off for
    spots that are re-priced in a later run -- Layer 2 caches whole charts
    rather than handing a store down to every call.
    """
    if store is None:
        return _price(ctx)
    payload = store.get_or_compute(_cache_key(ctx), lambda: _price(ctx).to_dict())
    return ActionEVs.from_dict(payload)


def clear_caches() -> None:
    """Drop every memoised player result. Only affects memory, not answers."""
    _stand_ev.cache_clear()
    _hit_ev.cache_clear()


# --------------------------------------------------------------------------
# Pricing one decision point
# --------------------------------------------------------------------------

def _price(ctx: DecisionContext, *, with_split: bool = True) -> ActionEVs:
    legal = ctx.available_actions()
    hand, upcard, rules = ctx.hand, ctx.upcard, ctx.rules
    counts = ctx.composition.counts
    total, soft = hand.best_total, hand.is_soft

    return ActionEVs(
        stand=_stand_ev(total, _is_natural(ctx), upcard, counts, rules),
        hit=(
            _hit_ev(total, soft, upcard, counts, rules)
            if Action.HIT in legal else None
        ),
        double=(
            _double_ev(total, soft, upcard, counts, rules)
            if Action.DOUBLE in legal else None
        ),
        split=(
            _split_ev(ctx)
            if with_split and Action.SPLIT in legal else None
        ),
        surrender=_surrender_ev(ctx) if Action.SURRENDER in legal else None,
    )


def _is_natural(ctx: DecisionContext) -> bool:
    """A two-card 21 pays as a blackjack only if it was dealt, not built by
    splitting -- which is the near-universal house rule."""
    return ctx.hand.is_blackjack and not ctx.is_split_hand


# --------------------------------------------------------------------------
# The individual actions
# --------------------------------------------------------------------------

@lru_cache(maxsize=MEMO_SIZE)
def _stand_ev(
    total: int,
    is_natural: bool,
    upcard: Rank,
    counts: tuple[float, ...],
    rules: Rules,
) -> float:
    """EV of standing: settle ``total`` against the dealer's outcomes.

    Win the bet when the dealer busts or finishes lower, lose it when the
    dealer finishes higher or has blackjack, push on a tie. In a peek game
    ``p_blackjack`` is 0, so that term only bites in no-hole-card games --
    where the player loses the whole wager to a dealer blackjack, doubled
    and split stakes included (this does not model "original bets only").
    """
    if total > 21:
        return -1.0

    dealer = dealer_distribution(upcard, Composition(counts), rules)
    if is_natural:
        # A natural is settled before anyone draws: it pushes against a
        # dealer blackjack and is paid the house's blackjack price
        # otherwise.
        return (1.0 - dealer.p_blackjack) * rules.bj_payout_multiplier

    ev = dealer.p_bust - dealer.p_blackjack
    for dealer_total, p in zip(range(17, 22), dealer.standing_totals):
        if total > dealer_total:
            ev += p
        elif total < dealer_total:
            ev -= p
    return ev


@lru_cache(maxsize=MEMO_SIZE)
def _hit_ev(
    total: int,
    soft: bool,
    upcard: Rank,
    counts: tuple[float, ...],
    rules: Rules,
) -> float:
    """EV of taking one more card and then playing on optimally.

    Average over the next card, weighted by the composition. Doubling and
    splitting are gone once a third card is out, so each successor is worth
    ``max(stand, hit)`` -- which is where the recursion closes.
    """
    cards_left = sum(counts)
    ev = 0.0
    for index, n in enumerate(counts):
        if n <= 0:
            continue
        new_total, new_soft = advance_total(total, soft, index + 1)
        rest = remove_one(counts, index)
        ev += (n / cards_left) * _hit_or_stand_ev(
            new_total, new_soft, upcard, rest, rules
        )
    return ev


def _hit_or_stand_ev(
    total: int,
    soft: bool,
    upcard: Rank,
    counts: tuple[float, ...],
    rules: Rules,
) -> float:
    if total > 21:
        return -1.0
    return max(
        _stand_ev(total, False, upcard, counts, rules),
        _hit_ev(total, soft, upcard, counts, rules),
    )


def _double_ev(
    total: int,
    soft: bool,
    upcard: Rank,
    counts: tuple[float, ...],
    rules: Rules,
) -> float:
    """EV of doubling: exactly one card, forced stand, twice the stake.

    The doubled stake is inside the number (a busted double is -2, not -1),
    which is what lets the caller just take the max over actions.
    """
    cards_left = sum(counts)
    ev = 0.0
    for index, n in enumerate(counts):
        if n <= 0:
            continue
        new_total, _ = advance_total(total, soft, index + 1)
        rest = remove_one(counts, index)
        ev += (n / cards_left) * _stand_ev(new_total, False, upcard, rest, rules)
    return 2.0 * ev


def _split_ev(ctx: DecisionContext) -> float:
    """EV of splitting, counting both resulting hands.

    Each hand keeps one card of the pair, is dealt one card, and is played
    out under the post-split rules (DAS, hit-split-aces,
    surrender-after-split). A hand that pairs again may split again, up to
    ``max_hands_after_splits``.

    One approximation, and it is the standard one (Griffin, *The Theory of
    Blackjack*): the hands are priced independently from the same
    post-split composition, rather than playing hand one to completion and
    dealing hand two out of what is left. Doing it exactly means tracking
    the shoe across sibling hands, which multiplies the state space by the
    number of hands for a correction on the order of 1e-4 of a bet. Noted
    here so the error has a name.
    """
    pair = ctx.hand.pair_rank
    assert pair is not None  # SPLIT is only legal on a pair
    return 2.0 * _one_split_hand_ev(
        pair, ctx.upcard, ctx.composition.counts, ctx.splits_so_far + 1, ctx.rules
    )


def _one_split_hand_ev(
    pair: Rank,
    upcard: Rank,
    counts: tuple[float, ...],
    splits_so_far: int,
    rules: Rules,
) -> float:
    """EV of *one* of the hands a split produces, averaged over its card."""
    cards_left = sum(counts)
    ev = 0.0
    for index, n in enumerate(counts):
        if n <= 0:
            continue
        rest = remove_one(counts, index)
        child = DecisionContext(
            hand=Hand((pair, Rank(index + 1))),
            upcard=upcard,
            composition=Composition(rest),
            rules=rules,
            splits_so_far=splits_so_far,
            is_split_hand=True,
            is_split_aces=pair is Rank.ACE,
        )
        # Splitting again is weighed separately below, so price the rest.
        value = _price(child, with_split=False).optimal_ev
        if Action.SPLIT in child.available_actions():
            # Paired again and allowed to resplit -- but only if that is
            # actually worth more than playing the pair out.
            value = max(
                value,
                2.0 * _one_split_hand_ev(
                    pair, upcard, rest, splits_so_far + 1, rules
                ),
            )
        ev += (n / cards_left) * value
    return ev


def _surrender_ev(ctx: DecisionContext) -> float:
    """EV of surrendering, in the same frame as every other action here.

    Late surrender happens after the peek, so it is a flat -0.5 and the
    frame question does not arise.

    Early surrender happens *before* it, so it also buys the player out of
    the dealer-blackjack loss -- which the other actions here are priced as
    not facing. Writing q for P(dealer blackjack) and V for a conditional
    (no-blackjack) value, any action is worth ``(1 - q)*V - q`` before the
    peek, so the surrender that is worth -0.5 before the peek is worth

        V = (q - 0.5) / (1 - q)

    in the conditional frame -- e.g. -0.28 rather than -0.5 against an ace,
    which is why early surrender is worth so much more than late.
    """
    if not (ctx.rules.early_surrender and ctx.rules.peek):
        return -0.5
    q = _p_dealer_blackjack(ctx.upcard, ctx.composition)
    return (q - 0.5) / (1.0 - q)


def _p_dealer_blackjack(upcard: Rank, composition: Composition) -> float:
    """P(the hole card completes a blackjack), before any peek."""
    if upcard is Rank.ACE:
        return composition.p(Rank.TEN)
    if upcard is Rank.TEN:
        return composition.p(Rank.ACE)
    return 0.0


def _cache_key(ctx: DecisionContext) -> str:
    """Stable store key for one decision point."""
    hand = ",".join(str(int(c)) for c in ctx.hand.cards)
    comp = ",".join(_format_count(c) for c in ctx.composition.counts)
    flags = f"{ctx.splits_so_far}{int(ctx.is_split_hand)}{int(ctx.is_split_aces)}"
    return f"ev/actions:{ctx.rules.stable_id()}:{hand}:{int(ctx.upcard)}:{comp}:{flags}"


def _format_count(count: float) -> str:
    return str(int(count)) if count == int(count) else repr(count)
