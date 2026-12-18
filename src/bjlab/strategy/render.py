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

from ..core import Action, Rank, Rules
from ..ev import ActionEVs
from .basic import HARD_TOTALS, SOFT_TOTALS, Kind, StrategyChart
from .deviations import DeviationChart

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
        spot = f"{row_label(kind, total)} v {UPCARD_LABELS[UPCARD_ORDER.index(upcard)]}"
        sign = ">=" if d.direction == "at_or_above" else "<="
        lines.append(
            f"  {spot:<12} {d.action.value:<10} at TC {sign} {d.index:+5.1f}"
            f"   (basic: {d.basic_action.value.lower()})"
        )
    if not chart.deviations:
        lines.append("  (none)")
    return "\n".join(lines)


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
