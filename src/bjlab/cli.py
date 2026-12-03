"""Command-line interface. Subcommands mirror the layer stack:

    bjlab ev          price one hand vs one upcard        (Layer 1)
    bjlab strategy    basic-strategy chart for a ruleset  (Layer 2)
    bjlab deviations  deviation chart for a ruleset       (Layer 2)
    bjlab sim         Monte Carlo shoe simulation         (Layer 3, planned)
    bjlab session     bankroll math from sim output       (Layer 4, planned)

Planned subcommands parse their intended arguments and then report that
they are not implemented yet.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from . import __version__
from .core import Composition, DecisionContext, Hand, Rank, Rules

_PLANNED = {
    "sim": "bjlab.sim.engine",
    "session": "bjlab.session.stats",
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bjlab",
        description="Open, legible blackjack advantage-play lab.",
    )
    parser.add_argument("--version", action="version", version=f"bjlab {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("ev", help="EV of each action for one hand vs one upcard (Layer 1)")
    ev.add_argument("--hand", required=True, help='comma-separated cards, e.g. "A,7" or "10,10"')
    ev.add_argument("--upcard", required=True, help='dealer upcard, e.g. "6" or "A"')
    _add_rules_arguments(ev)

    st = sub.add_parser("strategy", help="generate or fetch a basic-strategy chart (Layer 2)")
    _add_rules_arguments(st)
    st.add_argument("--json", metavar="PATH", help="also write the chart, EVs included, as JSON")
    _add_cache_arguments(st)

    dv = sub.add_parser("deviations", help="generate or fetch a deviation chart (Layer 2)")
    _add_rules_arguments(dv)
    dv.add_argument(
        "--counts", default="-5:10", metavar="LO:HI",
        help="inclusive range of true counts to search (default -5:10)",
    )
    dv.add_argument("--json", metavar="PATH", help="also write the chart as JSON")
    _add_cache_arguments(dv)

    sm = sub.add_parser("sim", help="run the Monte Carlo shoe sim (Layer 3)")
    _add_rules_arguments(sm)
    sm.add_argument("--rounds", type=int, default=1_000_000)
    sm.add_argument("--seed", type=int)

    se = sub.add_parser("session", help="bankroll math from sim output (Layer 4)")
    se.add_argument("--sim", help="path to saved sim results")
    se.add_argument("--bankroll", type=float)
    se.add_argument("--spread", help='true-count->wager map as JSON, e.g. \'{"1": 25, "3": 100}\'')
    se.add_argument("--rounds-per-hour", type=float, default=100.0)

    return parser


def _add_rules_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--rules", metavar="PATH",
        help="Rules JSON file, any subset of Rules fields (default: Rules() defaults)",
    )
    parser.add_argument("--decks", type=int, help="override the number of decks")


def _add_cache_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache-dir", metavar="DIR",
        help="where computed artifacts are kept (default: ~/.bjlab/cache)",
    )
    parser.add_argument(
        "--no-cache", action="store_true", help="compute from scratch and keep nothing"
    )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command in _PLANNED:
        print(
            f"bjlab {args.command}: not implemented yet -- see "
            f"{_PLANNED[args.command]} for the planned behavior",
            file=sys.stderr,
        )
        return 2
    try:
        handler = {"ev": _run_ev, "strategy": _run_strategy, "deviations": _run_deviations}
        return handler[args.command](args)
    except (ValueError, OSError) as error:
        print(f"bjlab {args.command}: {error}", file=sys.stderr)
        return 1


# --------------------------------------------------------------------------
# bjlab ev
# --------------------------------------------------------------------------

def _run_ev(args: argparse.Namespace) -> int:
    from .ev import action_evs
    from .strategy import describe_rules

    rules = _load_rules(args)
    hand = Hand(tuple(Rank.from_str(card) for card in args.hand.split(",")))
    upcard = Rank.from_str(args.upcard)
    if hand.n_cards < 2:
        raise ValueError("a hand needs at least two cards")

    composition = Composition.from_decks(rules.n_decks)
    for card in (*hand.cards, upcard):
        composition = composition.remove(card)
    evs = action_evs(
        DecisionContext(hand=hand, upcard=upcard, composition=composition, rules=rules)
    )

    print(f"{args.hand} ({_describe_hand(hand)}) vs {args.upcard} -- {describe_rules(rules)}")
    print()
    ranked = sorted(evs.as_dict().items(), key=lambda item: item[1], reverse=True)
    for i, (action, ev) in enumerate(ranked):
        print(f"  {action.value:<10} {ev:+.5f}" + ("   <- best" if i == 0 else ""))
    print()
    print("EVs per initial bet, fresh shoe minus the cards shown"
          + ("; conditional on no dealer blackjack." if rules.peek else "."))
    return 0


def _describe_hand(hand: Hand) -> str:
    if hand.is_blackjack:
        return "blackjack"
    if hand.is_bust:
        return f"bust, {hand.hard_total}"
    return f"{'soft' if hand.is_soft else 'hard'} {hand.best_total}"


# --------------------------------------------------------------------------
# bjlab strategy
# --------------------------------------------------------------------------

def _run_strategy(args: argparse.Namespace) -> int:
    from .strategy import (
        basic_strategy_key,
        describe_rules,
        generate_basic_strategy,
        render_chart,
    )

    rules = _load_rules(args)
    store = _open_store(args)
    if store.get(basic_strategy_key(rules)) is None:
        print(
            f"Deriving basic strategy for {describe_rules(rules)} "
            "(about a minute; cached afterwards)...",
            file=sys.stderr,
            flush=True,
        )
    chart = generate_basic_strategy(rules, store)

    print(render_chart(chart))
    if args.json:
        Path(args.json).write_text(
            json.dumps(chart.to_dict(), indent=1, sort_keys=True), encoding="utf-8"
        )
    return 0


# --------------------------------------------------------------------------
# bjlab deviations
# --------------------------------------------------------------------------

def _run_deviations(args: argparse.Namespace) -> int:
    from .strategy import (
        deviations_key,
        describe_rules,
        generate_deviations,
        render_deviations,
    )

    rules = _load_rules(args)
    counts = _parse_count_range(args.counts)
    store = _open_store(args)
    if store.get(deviations_key(rules, counts, None)) is None:
        print(
            f"Deriving deviations for {describe_rules(rules)} over true counts "
            f"{counts[0]:+d}..{counts[-1]:+d} -- one full chart per count, "
            "so this takes a while; cached afterwards.",
            file=sys.stderr,
            flush=True,
        )
    chart = generate_deviations(
        rules, counts, store,
        progress=lambda tc: print(f"  pricing TC {tc:+d}", file=sys.stderr, flush=True),
    )

    print(render_deviations(chart))
    if args.json:
        Path(args.json).write_text(
            json.dumps(chart.to_dict(), indent=1, sort_keys=True), encoding="utf-8"
        )
    return 0


def _parse_count_range(text: str) -> tuple[int, ...]:
    try:
        lo, hi = (int(part) for part in text.split(":"))
    except ValueError:
        raise ValueError(f"--counts must look like LO:HI, e.g. -5:10; got {text!r}") from None
    if lo > 0 or hi < 0:
        raise ValueError("--counts must include 0, where basic strategy is read off")
    return tuple(range(lo, hi + 1))


# --------------------------------------------------------------------------
# Shared
# --------------------------------------------------------------------------

def _open_store(args: argparse.Namespace):
    from .store import InMemoryStore, JsonStore

    return InMemoryStore() if args.no_cache else JsonStore(args.cache_dir)



def _load_rules(args: argparse.Namespace) -> Rules:
    fields: dict = {}
    if args.rules:
        fields = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        known = {f.name for f in dataclasses.fields(Rules)}
        unknown = set(fields) - known
        if unknown:
            raise ValueError(f"unknown Rules fields: {', '.join(sorted(unknown))}")
    if args.decks is not None:
        fields["n_decks"] = args.decks
    return Rules(**fields)


if __name__ == "__main__":
    raise SystemExit(main())
