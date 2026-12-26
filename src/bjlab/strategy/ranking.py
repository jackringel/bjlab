"""Starting hands ranked by EV: what a basic-strategy chart says each hand
is worth.

Not a new derivation but a way of reading one. A generated chart already
carries every cell's EVs (``StrategyChart.evs``); this sorts them, then
averages each row over the upcards to answer "how good is it to be dealt
a hard 16?". Two rankings:

    cells   each hand against each upcard, by the EV of the chart's play
            there (A,9 v 8 and T,T v 8 first; the surrenders last, at -0.5)
    rows    each hand over all upcards (T,T and A,9 first, hard 16 last)

**Which hands.** Every two-card hand you can be dealt except a natural,
each in the cell it reads (``StrategyChart.key_for``): a pair in its pair
row, anything else in its total row. So every dealt hand counts exactly
once, and the rows that exist only for a pair that cannot split (hard 4 is
2,2; soft 12 is A,A) or that two cards never make (hard and soft 21) do
not appear. Nor does hard 20: T,T is the only two-card hard 20.

**Weights.** A cell's ``share`` is the fraction of all rounds, off the top
of a fresh shoe, in which you are dealt one of its hands against its
upcard *and get to play it*:

    share(cell) = sum over its hands h of  P(h, upcard) * (1 - q)

where ``q`` is P(the hole card gives the dealer blackjack | h, upcard) in
a peek game, since there you never act against a dealer blackjack, and 0
in a no-hole-card game, where you always act. That is the frame every EV
in the chart is already in (conditional on no dealer blackjack where the
dealer peeks), so a row is simply its cells averaged by share:

    EV(row) = sum_u share(row, u) * EV(row, u)  /  sum_u share(row, u)

-- the average EV of the decision you make holding that hand. Card removal
is exact throughout: your two cards change the odds of every upcard and of
the dealer's hole card.

**The house edge comes free.** The shares of all cells add up to the
rounds that no natural settles (about 91% at six decks). Put the naturals
back and the sum is the EV of a round played by the chart, off the top of
a fresh shoe -- minus the house edge, exactly:

    ev_per_round = sum over cells of  share * EV
                   + payout * P(you have a natural and the dealer has not)
                   - P(the dealer has a natural and you have not)

A natural pushes against a natural. In a no-hole-card game the last term
is left out: there you play against the dealer's blackjack, and the cell
EVs already settle against it. -0.53% for the default game; the tests
check it against the published house edge, and the Layer 3 sim estimates
the same number by dealing shoes.

**One approximation**, the chart's own: a cell is priced as the average of
every hand that makes its total (``price_cell``), so the hard-16 cell's EV
also counts 8,8 played as a 16, though 8,8 is ranked as a pair. A single
hand's own EV can differ in the third or fourth decimal; ``bjlab ev``
prices one exactly.

A few milliseconds of arithmetic on a chart already in hand, so nothing is
cached.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core import Action, Composition, Rank, Rules
from .basic import ChartKey, Kind, StrategyChart, _all_hands, _ways_to_deal


@dataclass(frozen=True)
class RankedCell:
    """One hand against one upcard: the chart's play there, its EV per
    initial bet, and the share of rounds in which you play it."""

    key: ChartKey
    action: Action
    ev: float
    share: float


@dataclass(frozen=True)
class RankedRow:
    """One hand against every upcard: its cells' EVs averaged by share,
    and the share of rounds in which you play it."""

    kind: Kind
    total: int
    ev: float
    share: float


@dataclass(frozen=True)
class HandRanking:
    """Both rankings of one chart, best first, and what every hand comes
    to together: ``ev_per_round``, the EV of a round played by the chart
    (naturals included) off the top of a fresh shoe -- minus the house
    edge."""

    rules: Rules
    cells: tuple[RankedCell, ...]
    rows: tuple[RankedRow, ...]
    ev_per_round: float

    def to_dict(self) -> dict:
        """JSON-ready: rules, the EV per round, then rows and cells, best
        first. Upcards are rank values (ace = 1), as in chart keys."""
        return {
            "rules": self.rules.to_dict(),
            "ev_per_round": self.ev_per_round,
            "rows": [
                {"kind": r.kind, "total": r.total, "ev": r.ev, "share": r.share}
                for r in self.rows
            ],
            "cells": [
                {
                    "kind": c.key[0], "total": c.key[1], "upcard": int(c.key[2]),
                    "action": c.action.value, "ev": c.ev, "share": c.share,
                }
                for c in self.cells
            ],
        }


def rank_hands(chart: StrategyChart) -> HandRanking:
    """Rank the hands of a generated chart by EV, per upcard and overall.

    Needs the chart's EVs, so a hand-entered chart (which has none) is
    refused.
    """
    if not chart.evs:
        raise ValueError("ranking hands needs a chart with EVs (a generated one)")

    shares, naturals = _tally(chart)
    cells = sorted(
        (
            RankedCell(
                key=key,
                action=chart.table[key],
                ev=chart.evs[key].optimal_ev,
                share=share,
            )
            for key, share in shares.items()
        ),
        key=lambda cell: (-cell.ev, -cell.share),
    )

    totals: dict[tuple[Kind, int], tuple[float, float]] = {}
    for cell in cells:
        kind, total, _ = cell.key
        share, weighted = totals.get((kind, total), (0.0, 0.0))
        totals[(kind, total)] = (share + cell.share, weighted + cell.share * cell.ev)
    rows = sorted(
        (
            RankedRow(kind=kind, total=total, ev=weighted / share, share=share)
            for (kind, total), (share, weighted) in totals.items()
        ),
        key=lambda row: (-row.ev, -row.share),
    )
    ev_per_round = naturals + sum(cell.share * cell.ev for cell in cells)
    return HandRanking(
        rules=chart.rules, cells=tuple(cells), rows=tuple(rows), ev_per_round=ev_per_round
    )


def _tally(chart: StrategyChart) -> tuple[dict[ChartKey, float], float]:
    """Every two-card deal against every upcard, off the top of a fresh
    shoe. Returns the share of all rounds in which you play each cell
    (dealt one of its hands against its upcard, and in a peek game the
    dealer has no blackjack), and what the naturals are worth per round."""
    rules = chart.rules
    fresh = Composition.from_decks(rules.n_decks)
    shares: dict[ChartKey, float] = {}
    naturals = 0.0
    for upcard in Rank:
        shoe = fresh.remove(upcard)
        two_card_deals = shoe.total * (shoe.total - 1) / 2
        for hand in _all_hands(2):
            p_dealt = fresh.p(upcard) * _ways_to_deal(shoe, hand) / two_card_deals
            unseen = shoe
            for card in hand.cards:
                unseen = unseen.remove(card)
            q = _p_dealer_blackjack(upcard, unseen)
            if hand.is_blackjack:
                naturals += p_dealt * (1.0 - q) * rules.bj_payout_multiplier
                continue
            if rules.peek:
                naturals -= p_dealt * q
                p_dealt *= 1.0 - q
            key = chart.key_for(hand, upcard)
            shares[key] = shares.get(key, 0.0) + p_dealt
    return shares, naturals


def _p_dealer_blackjack(upcard: Rank, unseen: Composition) -> float:
    """P(the hole card, drawn from ``unseen``, completes a dealer natural)."""
    if upcard is Rank.ACE:
        return unseen.p(Rank.TEN)
    if upcard is Rank.TEN:
        return unseen.p(Rank.ACE)
    return 0.0
