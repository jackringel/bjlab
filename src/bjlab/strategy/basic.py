"""Basic-strategy charts: optimal action for every spot under fixed Rules.

A chart row is a *total*, but Layer 1 prices *hands*: a sixteen made of
T,6 leaves a different shoe behind than one made of 9,7, and the EVs
differ in the third decimal. So each cell is priced over every hand that
can make its total, weighted by how often that hand is dealt, and the
chart records the action that wins the weighted average. That is what a
published "total-dependent" chart is, derived rather than copied.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import combinations_with_replacement
from typing import Iterator, Literal, Mapping, Sequence

from ..core import Action, Composition, DecisionContext, Hand, Rank, Rules
from ..ev import ActionEVs, action_evs
from ..store import Store

Kind = Literal["hard", "soft", "pair"]

# ("hard", 16, Rank.TEN) -> hard 16 vs ten; ("soft", 18, Rank.NINE) -> A,7
# vs 9; ("pair", 8, Rank.SIX) -> 8,8 vs 6 (pairs keyed by the paired rank's
# int value, aces = 1).
ChartKey = tuple[Kind, int, Rank]

_DEFAULT_RULES = Rules()

# Store keys of basic-strategy charts start with this, then the rules id.
BASIC_STRATEGY_PREFIX = "strategy/basic:"

# Hard 4 and soft 12 only arise as 2,2 and A,A, which are usually split
# rather than played -- but a player who has run out of splits still needs
# a row to read, so the chart covers them. Hard and soft 21 need three
# cards (a two-card 21 is a natural and is never played out).
HARD_TOTALS = range(4, 22)
SOFT_TOTALS = range(12, 22)


@dataclass(frozen=True)
class StrategyChart:
    """Optimal action per (spot, upcard) under ``rules`` at a fresh shoe.

    ``table`` is the chart as you would print it: one action per cell.
    ``evs`` carries what that action was chosen from, and generated charts
    always fill it in -- it is what lets ``best_legal`` answer "the chart
    says double, but this is a three-card hand" without guessing. A chart
    typed in from a book can leave it empty.
    """

    rules: Rules
    table: Mapping[ChartKey, Action]
    evs: Mapping[ChartKey, ActionEVs] = field(default_factory=dict)

    def lookup(self, hand: Hand, upcard: Rank) -> Action:
        """Chart action for ``hand`` vs ``upcard``.

        Pairs are looked up as pairs first; if the chart has no pair entry
        (a chart that says "never split this"), falls back to the hand's
        soft/hard total.
        """
        return self.table[self.key_for(hand, upcard)]

    def best_legal(
        self, hand: Hand, upcard: Rank, legal: frozenset[Action]
    ) -> Action:
        """The chart's action, or the best one that is actually available.

        Charts are written for the first two cards, where doubling and
        splitting are on the table; a hand that has already been hit, or a
        split hand at a no-DAS table, has to fall back. With ``evs`` in
        hand the fallback is just the next-best action by EV. Without it
        (a hand-entered chart) the conventional substitutions apply:
        double becomes hit, surrender becomes hit, split becomes whatever
        the total row says.
        """
        action = self.lookup(hand, upcard)
        if action in legal:
            return action

        key = self.key_for(hand, upcard)
        priced = self.evs.get(key)
        if priced is not None:
            ranked = {a: ev for a, ev in priced.as_dict().items() if a in legal}
            if ranked:
                return max(ranked, key=ranked.__getitem__)

        if action is Action.SPLIT:
            kind: Kind = "soft" if hand.is_soft else "hard"
            action = self.table.get((kind, hand.best_total, upcard), Action.HIT)
            if action in legal:
                return action
        return Action.HIT if Action.HIT in legal else Action.STAND

    def key_for(self, hand: Hand, upcard: Rank) -> ChartKey:
        """The cell ``hand`` reads: its pair row if the chart has one, else
        its soft or hard total."""
        if hand.is_pair:
            pair_key: ChartKey = ("pair", int(hand.pair_rank), upcard)
            if pair_key in self.table:
                return pair_key
        kind: Kind = "soft" if hand.is_soft else "hard"
        key: ChartKey = (kind, hand.best_total, upcard)
        if key not in self.table:
            raise KeyError(
                f"no chart entry for {kind} {hand.best_total} vs {upcard.name}"
            )
        return key

    def to_dict(self) -> dict:
        """JSON-ready payload for ``bjlab.store``."""
        return {
            "rules": self.rules.to_dict(),
            "evs": {encode_chart_key(k): v.to_dict() for k, v in self.evs.items()},
            "table": {encode_chart_key(k): v.value for k, v in self.table.items()},
        }

    @staticmethod
    def from_dict(payload: dict) -> "StrategyChart":
        return StrategyChart(
            rules=Rules(**payload["rules"]),
            table={decode_chart_key(k): Action(v) for k, v in payload["table"].items()},
            evs={
                decode_chart_key(k): ActionEVs.from_dict(v)
                for k, v in payload["evs"].items()
            },
        )


def generate_basic_strategy(rules: Rules, store: Store | None = None) -> StrategyChart:
    """Derive (or fetch) the basic-strategy chart for ``rules``.

    Every cell of the chart is computed from Layer 1 at a fresh-shoe
    composition: no table is copied in, and changing a rule changes the
    chart because it changes the EVs underneath it.

    This is the expensive call in the package -- a few hundred spots, each
    a full recursion, about a minute for a six-deck game -- so pass a
    ``store`` to keep the result.
    """
    rules = strategy_rules(rules)
    if store is None:
        return _generate(rules)
    payload = store.get_or_compute(
        basic_strategy_key(rules), lambda: _generate(rules).to_dict()
    )
    return StrategyChart.from_dict(payload)


def strategy_rules(rules: Rules) -> Rules:
    """``rules`` with the fields that never move a chart cell reset to
    their defaults: penetration (where the cut card sits) and whether
    insurance is offered. Charts are generated, labelled and cached under
    these, so a sim at a different penetration reuses the same chart
    rather than re-deriving it."""
    return replace(
        rules,
        penetration=_DEFAULT_RULES.penetration,
        insurance_offered=_DEFAULT_RULES.insurance_offered,
    )


def basic_strategy_key(rules: Rules) -> str:
    """Store key for the basic-strategy chart of ``rules``."""
    return f"{BASIC_STRATEGY_PREFIX}{strategy_rules(rules).stable_id()}"


def price_cell(
    kind: Kind,
    total: int,
    upcard: Rank,
    rules: Rules,
    shoe: Composition | None = None,
) -> ActionEVs:
    """The EVs behind one chart cell: each hand that makes this total,
    priced by Layer 1, then averaged by how often it is dealt.

    This is the whole of basic-strategy generation for one cell, so it is
    also the way to ask *why* a chart says what it says. ``shoe`` is the
    composition before anything is dealt -- a fresh shoe by default, or a
    count-shifted one when Layer 2 is looking for deviations.
    """
    if shoe is None:
        shoe = Composition.from_decks(rules.n_decks)
    shoe = shoe.remove(upcard)
    priced = [
        (_ways_to_deal(shoe, hand), action_evs(_spot(hand, upcard, shoe, rules)))
        for hand in representative_hands(kind, total)
    ]
    # SPLIT belongs to the pair rows only: a hard 16 row is read by a
    # player holding 8,8 who cannot split, and by one holding T,6 who never
    # could.
    return _blend(priced, keep_split=kind == "pair")


def chart_rows() -> Iterator[tuple[Kind, int]]:
    """Every row of a chart, in the order charts are conventionally printed."""
    for total in HARD_TOTALS:
        yield "hard", total
    for total in SOFT_TOTALS:
        yield "soft", total
    for rank in Rank:
        yield "pair", int(rank)


@lru_cache(maxsize=None)
def representative_hands(kind: Kind, total: int) -> tuple[Hand, ...]:
    """The hands a chart cell stands for.

    Two cards where two cards can make the total, three where they cannot
    (hard and soft 21 -- a two-card 21 is a natural, which is paid rather
    than played). A pair row means exactly one hand.
    """
    if kind == "pair":
        rank = Rank(total)
        return (Hand((rank, rank)),)

    for size in (2, 3):
        hands = tuple(
            hand
            for hand in _all_hands(size)
            if not hand.is_blackjack
            and hand.best_total == total
            and hand.is_soft == (kind == "soft")
        )
        if hands:
            return hands
    raise ValueError(f"no hand makes {kind} {total}")


def _all_hands(size: int) -> Iterator[Hand]:
    """Every distinct multiset of ``size`` ranks. Order never matters to a
    total, so combinations-with-replacement covers each hand once."""
    for cards in combinations_with_replacement(tuple(Rank), size):
        yield Hand(cards)


def price_chart(rules: Rules, shoe: Composition | None = None) -> dict[ChartKey, ActionEVs]:
    """``price_cell`` for every cell of the chart, in reading order."""
    rows = list(chart_rows())

    # Upcard-major, which is not how charts are read but is how they are
    # cheapest to compute: Layer 1's memo is keyed on the cards left, and
    # every hand against a given upcard shares most of those states.
    # Interleaving the upcards evicts them between hands instead.
    priced = {
        (kind, total, upcard): price_cell(kind, total, upcard, rules, shoe)
        for upcard in Rank
        for kind, total in rows
    }

    # ...and then back into reading order.
    return {
        (kind, total, upcard): priced[(kind, total, upcard)]
        for kind, total in rows
        for upcard in Rank
    }


def _generate(rules: Rules) -> StrategyChart:
    evs = price_chart(rules)
    table = {key: cell.optimal for key, cell in evs.items()}
    return StrategyChart(rules=rules, table=table, evs=evs)


def _spot(hand: Hand, upcard: Rank, shoe: Composition, rules: Rules) -> DecisionContext:
    """The decision this hand faces: the shoe minus everything on the table."""
    composition = shoe
    for card in hand.cards:
        composition = composition.remove(card)
    return DecisionContext(
        hand=hand, upcard=upcard, composition=composition, rules=rules
    )


def _ways_to_deal(shoe: Composition, hand: Hand) -> float:
    """How many ways ``hand`` can be dealt out of ``shoe``.

    Proportional to the probability of holding it, which is all the
    weighted average needs; the shared ``C(cards left, hand size)``
    denominator cancels. The product of ``C(n, k)`` over the hand's ranks
    is written as falling factorials so that it means the same thing for a
    count-shifted shoe, whose counts are fractional.
    """
    ways = 1.0
    for rank in set(hand.cards):
        n, k = shoe.count(rank), hand.cards.count(rank)
        for i in range(k):
            ways *= (n - i) / (i + 1)
    return ways


def _blend(priced: Sequence[tuple[float, ActionEVs]], keep_split: bool) -> ActionEVs:
    """Weighted average of several hands' EVs into one chart cell.

    An action counts only if every hand in the cell can take it, so a cell
    never recommends something some of its hands cannot do.
    """
    total_weight = sum(weight for weight, _ in priced)
    fields = ("stand", "hit", "double", "split", "surrender")
    averaged: dict[str, float | None] = {}
    for name in fields:
        values = [(weight, getattr(evs, name)) for weight, evs in priced]
        dropped = (name == "split" and not keep_split)
        if dropped or any(value is None for _, value in values):
            averaged[name] = None
        else:
            averaged[name] = sum(w * v for w, v in values) / total_weight
    return ActionEVs(**averaged)


def encode_chart_key(key: ChartKey) -> str:
    kind, total, upcard = key
    return f"{kind}:{total}:{int(upcard)}"


def decode_chart_key(encoded: str) -> ChartKey:
    kind, total, upcard = encoded.split(":")
    return (kind, int(total), Rank(int(upcard)))  # type: ignore[return-value]
