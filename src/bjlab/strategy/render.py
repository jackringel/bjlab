"""Plain-text chart rendering, in the notation published charts use.

A chart cell is one or two letters. The first is the play; a second,
lower-case letter appears only where the play is not always available and
says what to do instead:

    H   hit                 Dh  double, else hit     Rh  surrender, else hit
    S   stand               Ds  double, else stand   Rs  surrender, else stand
    P   split                                        Rp  surrender, else split

Doubling and surrender are first-two-cards plays, so a three-card hand or a
table without the rule falls back. The fallback is read off the cell's EVs
-- the best of hit, stand and split -- rather than assumed.
"""

from __future__ import annotations

import textwrap

from ..core import Action, Rank, Rules
from ..ev import ActionEVs
from .basic import HARD_TOTALS, SOFT_TOTALS, Kind, StrategyChart
from .deviations import DeviationChart
from .ranking import HandRanking

ACTION_LETTERS = {
    Action.HIT: "H",
    Action.STAND: "S",
    Action.DOUBLE: "D",
    Action.SPLIT: "P",
    Action.SURRENDER: "R",
}
_NEEDS_FALLBACK = (Action.DOUBLE, Action.SURRENDER)
_FALLBACKS = (Action.HIT, Action.STAND, Action.SPLIT)

UPCARD_LABELS = ("2", "3", "4", "5", "6", "7", "8", "9", "T", "A")
UPCARD_ORDER = (*(Rank(v) for v in range(2, 11)), Rank.ACE)


def cell_code(evs: ActionEVs) -> str:
    """Published-chart code for one cell: 'H', 'S', 'P', 'Dh', 'Rp', ..."""
    best = evs.optimal
    if best not in _NEEDS_FALLBACK:
        return ACTION_LETTERS[best]
    options = {a: ev for a, ev in evs.as_dict().items() if a in _FALLBACKS}
    fallback = max(options, key=options.__getitem__)
    return ACTION_LETTERS[best] + ACTION_LETTERS[fallback].lower()


def render_chart(chart: StrategyChart) -> str:
    """The whole chart as fixed-width text, rows as ``display_rows`` orders
    them, upcards 2 through A left to right."""
    lines = [
        f"Basic strategy -- {describe_rules(chart.rules)}",
        "",
        "         " + "".join(f"{label:>4}" for label in UPCARD_LABELS),
    ]
    previous_kind = None
    for kind, total in display_rows():
        if kind != previous_kind:
            lines.append("")
            previous_kind = kind
        cells = []
        for upcard in UPCARD_ORDER:
            key = (kind, total, upcard)
            evs = chart.evs.get(key)
            cells.append(cell_code(evs) if evs else ACTION_LETTERS[chart.table[key]])
        lines.append(f"{row_label(kind, total):<9}" + "".join(f"{c:>4}" for c in cells))
    lines += ["", _LEGEND]
    return "\n".join(lines)


def render_deviations(chart: DeviationChart) -> str:
    """Deviation list, one index play per line, in chart order."""
    counts = chart.true_counts
    lines = [
        f"Hi-Lo deviations -- {describe_rules(chart.rules)}",
        f"(searched true counts {counts[0]:+d} to {counts[-1]:+d}; "
        "index = the exact count where the play changes)",
        "",
    ]
    for d in chart.deviations:
        kind, total, upcard = d.key
        spot = f"{row_label(kind, total)} v {upcard_label(upcard)}"
        sign = ">=" if d.direction == "at_or_above" else "<="
        lines.append(
            f"  {spot:<12} {d.action.value:<10} at TC {sign} {d.index:+5.1f}"
            f"   (basic: {d.basic_action.value.lower()})"
        )
    if not chart.deviations:
        lines.append("  (none)")
    return "\n".join(lines)


def render_ranking(ranking: HandRanking, by_upcard: bool = False) -> str:
    """Starting hands best first: one line per hand, or with ``by_upcard``
    one per hand and upcard, each with the chart's play there."""
    rules = ranking.rules
    lines = [f"Starting hands ranked by EV -- {describe_rules(rules)}", ""]
    if by_upcard:
        lines.append(f"  {'#':>3}  {'Hand':<8} {'v':>2}  {'Play':<10} {'EV':>8}  {'Share':>7}")
        for i, cell in enumerate(ranking.cells, start=1):
            kind, total, upcard = cell.key
            lines.append(
                f"  {i:>3}  {row_label(kind, total):<8} {upcard_label(upcard):>2}  "
                f"{cell.action.value.lower():<10} {cell.ev:>+8.4f}  {cell.share:>7.3%}"
            )
        ev_note = "EV: of the chart's play, per initial bet"
    else:
        lines.append(f"  {'#':>3}  {'Hand':<8} {'EV':>8}  {'Share':>7}")
        for i, row in enumerate(ranking.rows, start=1):
            lines.append(
                f"  {i:>3}  {row_label(row.kind, row.total):<8} "
                f"{row.ev:>+8.4f}  {row.share:>7.2%}"
            )
        ev_note = ("EV: of the chart's play, per initial bet, averaged over the "
                   "upcards by share")
    notes = (
        ev_note
        + ("; conditional on no dealer blackjack." if rules.peek else ".")
        + " Share: of all rounds, those in which you are dealt the hand"
        + (" and get to play it." if rules.peek else ".")
        + " Pairs are ranked as pairs (T,T is the only hard 20); naturals are"
        " not ranked."
    )
    lines += [
        "",
        textwrap.fill(describe_ev_per_round(ranking.ev_per_round), width=78),
        "",
        textwrap.fill(notes, width=78),
    ]
    return "\n".join(lines)


def describe_ev_per_round(ev: float) -> str:
    """One sentence on what playing a chart is worth (``HandRanking.ev_per_round``)."""
    edge = f"a {-ev:.3%} house edge" if ev < 0 else f"a {ev:.3%} player edge"
    return (f"Playing the chart: EV {ev:+.3%} per round, naturals included -- "
            f"{edge}, exact, off the top of a fresh shoe.")


def upcard_label(upcard: Rank) -> str:
    """'2'..'9', 'T', 'A', as chart columns are headed."""
    return UPCARD_LABELS[UPCARD_ORDER.index(upcard)]


def describe_rules(rules: Rules) -> str:
    """One-line summary of the rules that move strategy."""
    parts = [
        f"{rules.n_decks} deck{'s' if rules.n_decks != 1 else ''}",
        "H17" if rules.dealer_hits_soft_17 else "S17",
        "DAS" if rules.das else "no DAS",
    ]
    if rules.double_rule != "ANY_TWO":
        parts.append(f"double {rules.double_rule.replace('_', ' ').lower()}")
    if rules.late_surrender:
        parts.append("late surrender")
    elif rules.early_surrender:
        parts.append("early surrender")
    else:
        parts.append("no surrender")
    if rules.rsa:
        parts.append("RSA")
    if not rules.peek:
        parts.append("no hole card")
    parts.append(rules.blackjack_payout.replace("_TO_", ":"))
    return ", ".join(parts)


def display_rows() -> list[tuple[Kind, int]]:
    """The rows a printed chart shows, top to bottom: each group from the
    highest total down, aces first among the pairs. Hard and soft 21 are
    left out (nothing to decide). Soft 12 stays, labelled A,A like the
    pair: it is the row for an A,A that cannot be split."""
    hard = [("hard", total) for total in reversed(HARD_TOTALS) if total != 21]
    soft = [("soft", total) for total in reversed(SOFT_TOTALS) if total != 21]
    pairs = [("pair", 1)] + [("pair", value) for value in range(10, 1, -1)]
    return hard + soft + pairs


def row_label(kind: str, total: int) -> str:
    """'Hard 16'; soft totals and pairs as their cards: 'A,7', 'T,T'."""
    if kind == "pair":
        return f"{_card(total)},{_card(total)}"
    if kind == "soft":
        return f"A,{_card(total - 11)}"
    return f"Hard {total}"


def _card(value: int) -> str:
    return "A" if value == 1 else ("T" if value == 10 else str(value))


_LEGEND = (
    "H hit  S stand  P split  Dh/Ds double, else hit/stand  "
    "Rh/Rs/Rp surrender, else hit/stand/split"
)
