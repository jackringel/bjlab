"""Command-line interface. Subcommands mirror the layer stack:

    bjlab ev          price one hand vs one upcard        (Layer 1)
    bjlab strategy    basic-strategy chart for a ruleset  (Layer 2)
    bjlab deviations  deviation chart for a ruleset       (Layer 2)
    bjlab charts      browse every chart saved so far     (Layer 2)
    bjlab rank        starting hands ranked by EV         (Layer 2)
    bjlab sim         Monte Carlo shoe simulation         (Layer 3)
    bjlab session     bankroll math from sim output       (Layer 4)
    bjlab ui          all of the above in the browser     (needs the ui extra)
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .core import Composition, DecisionContext, Hand, Rank, Rules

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

    ch = sub.add_parser("charts", help="list, print or export saved charts (Layer 2)")
    ch.add_argument(
        "number", type=int, nargs="?",
        help="which saved ruleset to show (from the list); omit to list them all",
    )
    ch.add_argument("--html", metavar="PATH",
                    help="write the chart as a colour-coded web page (hover cells for EVs)")
    ch.add_argument(
        "--cache-dir", metavar="DIR",
        help="where computed artifacts are kept (default: ~/.bjlab/cache)",
    )

    rk = sub.add_parser(
        "rank", help="starting hands ranked by EV, read off the basic-strategy chart (Layer 2)"
    )
    _add_rules_arguments(rk)
    rk.add_argument("--by-upcard", action="store_true",
                    help="rank each hand against each upcard instead, with the chart's play")
    rk.add_argument("--json", metavar="PATH", help="also write both rankings as JSON")
    _add_cache_arguments(rk)

    sm = sub.add_parser("sim", help="run the Monte Carlo shoe sim (Layer 3)")
    _add_sim_arguments(sm)
    sm.add_argument("--json", metavar="PATH", help="also write the results as JSON")

    se = sub.add_parser("session", help="bankroll math from sim output (Layer 4)")
    se.add_argument(
        "--sim", metavar="PATH",
        help="saved sim results (from `bjlab sim --json`); otherwise the sim "
             "is fetched or run from the arguments below",
    )
    _add_sim_arguments(se)
    se.add_argument("--bankroll", type=float, required=True)
    se.add_argument("--rounds-per-hour", type=float,
                    help="table speed (default: a rule of thumb for --players, "
                         "about 210 heads-up and 52 at a full table)")
    how = se.add_mutually_exclusive_group(required=True)
    how.add_argument(
        "--spread", metavar="JSON",
        help='true count -> wager, e.g. \'{"0": 0, "1": 25, "3": 100}\' (0 = sit out)',
    )
    how.add_argument("--kelly", action="store_true", help="derive the spread by Kelly sizing")
    se.add_argument("--unit", type=float, help="betting increment for --kelly (default: min bet)")
    se.add_argument("--min-bet", type=float, default=10.0, help="table minimum (default 10)")
    se.add_argument("--max-bet", type=float, help="table maximum or your own cap")
    se.add_argument("--kelly-fraction", type=float, default=0.5,
                    help="fraction of full Kelly to bet (default 0.5)")
    se.add_argument("--wong-out", action="store_true",
                    help="sit out negative counts instead of betting the minimum")

    ui = sub.add_parser("ui", help='open the browser UI (needs: pip install -e ".[ui]")')
    ui.add_argument(
        "--cache-dir", metavar="DIR",
        help="where computed artifacts are kept (default: ~/.bjlab/cache)",
    )
    ui.add_argument("--port", type=int, default=8501, help="local port to serve on (default 8501)")
    ui.add_argument("--no-browser", action="store_true",
                    help="just serve; don't open a browser tab")

    return parser


def _add_rules_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--rules", metavar="PATH",
        help="Rules JSON file, any subset of Rules fields (default: Rules() defaults)",
    )
    parser.add_argument("--decks", type=int, help="override the number of decks")


def _add_sim_arguments(parser: argparse.ArgumentParser) -> None:
    _add_rules_arguments(parser)
    parser.add_argument("--rounds", type=int, default=1_000_000,
                        help="rounds to deal (default 1,000,000)")
    parser.add_argument("--seed", type=int, default=0,
                        help="RNG seed; same seed, same result (default 0)")
    parser.add_argument("--players", type=int, default=1,
                        help="seats taken at the table, yours included (default 1, heads-up)")
    parser.add_argument("--seat", type=int,
                        help="your seat, 1 = first base (default: the last seat, third base)")
    parser.add_argument(
        "--deviations", action="store_true",
        help="play Hi-Lo deviations and insurance, not just basic strategy "
             "(deriving the deviation chart takes 30+ min the first time)",
    )
    _add_cache_arguments(parser)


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
    try:
        handler = {
            "ev": _run_ev,
            "strategy": _run_strategy,
            "deviations": _run_deviations,
            "charts": _run_charts,
            "rank": _run_rank,
            "sim": _run_sim,
            "session": _run_session,
            "ui": _run_ui,
        }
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
    import textwrap

    from .strategy import describe_ev_per_round, rank_hands, render_chart

    chart = _basic_strategy(_load_rules(args), _open_store(args))

    print(render_chart(chart))
    print()
    print(textwrap.fill(describe_ev_per_round(rank_hands(chart).ev_per_round), width=78))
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
        insurance_index,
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
    chart = _deviation_chart(rules, store, counts)

    print(render_deviations(chart))
    print()
    print(f"Insurance: take it at TC >= {insurance_index(rules):+.2f}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(chart.to_dict(), indent=1, sort_keys=True), encoding="utf-8"
        )
    return 0


def _basic_strategy(rules: Rules, store):
    """Fetch the basic-strategy chart, saying so first if it has to be
    derived."""
    from .strategy import basic_strategy_key, describe_rules, generate_basic_strategy

    if store.get(basic_strategy_key(rules)) is None:
        print(
            f"Deriving basic strategy for {describe_rules(rules)} "
            "(about a minute; cached afterwards)...",
            file=sys.stderr,
            flush=True,
        )
    return generate_basic_strategy(rules, store)


def _deviation_chart(rules: Rules, store, counts=None):
    from .strategy import generate_deviations
    from .strategy.deviations import DEFAULT_TRUE_COUNTS

    return generate_deviations(
        rules, counts or DEFAULT_TRUE_COUNTS, store,
        progress=lambda tc: print(f"  pricing TC {tc:+d}", file=sys.stderr, flush=True),
    )


def _parse_count_range(text: str) -> tuple[int, ...]:
    try:
        lo, hi = (int(part) for part in text.split(":"))
    except ValueError:
        raise ValueError(f"--counts must look like LO:HI, e.g. -5:10; got {text!r}") from None
    if lo > 0 or hi < 0:
        raise ValueError("--counts must include 0, where basic strategy is read off")
    return tuple(range(lo, hi + 1))


# --------------------------------------------------------------------------
# bjlab charts
# --------------------------------------------------------------------------

def _run_charts(args: argparse.Namespace) -> int:
    from .store import JsonStore
    from .strategy import chart_page, render_chart, render_deviations, saved_charts

    store = JsonStore(args.cache_dir)
    saved = saved_charts(store)
    if not saved:
        print(f"No saved charts in {store.root} yet -- `bjlab strategy` makes one.")
        return 0

    if args.number is None:
        print(f"Saved charts in {store.root}:")
        print()
        for i, entry in enumerate(saved, start=1):
            kinds = []
            if entry.basic is not None:
                kinds.append("basic strategy")
            if entry.deviations:
                counts = entry.deviations[0].true_counts
                kinds.append(f"deviations (TC {counts[0]:+d}..{counts[-1]:+d})")
            print(f"  {i:>2}. {entry.description}")
            print(f"      {', '.join(kinds)}")
        print()
        print("`bjlab charts N` prints one; add `--html chart.html` for a colour-coded page.")
        return 0

    if not 1 <= args.number <= len(saved):
        raise ValueError(f"pick a number from 1 to {len(saved)} (`bjlab charts` lists them)")
    entry = saved[args.number - 1]
    deviations = entry.deviations[0] if entry.deviations else None
    if entry.basic is not None:
        print(render_chart(entry.basic))
    if deviations is not None:
        print()
        print(render_deviations(deviations))
    if args.html:
        if entry.basic is None:
            raise ValueError("this ruleset has deviations but no basic-strategy chart to draw")
        Path(args.html).write_text(chart_page(entry.basic, deviations), encoding="utf-8")
        print(f"\nWrote {args.html}", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------
# bjlab rank
# --------------------------------------------------------------------------

def _run_rank(args: argparse.Namespace) -> int:
    from .strategy import rank_hands, render_ranking

    ranking = rank_hands(_basic_strategy(_load_rules(args), _open_store(args)))

    print(render_ranking(ranking, by_upcard=args.by_upcard))
    if args.json:
        Path(args.json).write_text(json.dumps(ranking.to_dict(), indent=1), encoding="utf-8")
    return 0


# --------------------------------------------------------------------------
# bjlab sim
# --------------------------------------------------------------------------

def _run_sim(args: argparse.Namespace) -> int:
    from .strategy import describe_rules

    result = _simulate(args)
    rules = result.config.rules
    print(f"{result.config.n_rounds:,} rounds, {_describe_table(result.config)} -- "
          f"{describe_rules(rules)}, {rules.penetration:.0%} penetration")
    print()
    print(f"  {'TC':>4}  {'share':>7}  {'EV':>8}  {'+/-':>7}  {'SD':>5}")
    shown = [b for b in result.buckets if b.n_rounds >= _MIN_ROUNDS_SHOWN]
    for b in shown:
        print(f"  {b.true_count:>+4d}  {b.frequency:>7.2%}  {b.ev_per_round:>+8.4f}  "
              f"{b.ev_standard_error:>7.4f}  {b.var_per_round ** 0.5:>5.3f}")
    hidden = len(result.buckets) - len(shown)
    if hidden:
        print(f"  ({hidden} rarer counts with under {_MIN_ROUNDS_SHOWN:,} rounds each not shown)")
    print()
    print(f"Flat-bet EV: {result.ev_per_round:+.4f} per round")
    print("EV and SD per round of one unit, by floored true count at bet time; "
          "+/- is the EV's standard error.")
    if args.json:
        Path(args.json).write_text(
            json.dumps(result.to_dict(), indent=1), encoding="utf-8"
        )
    return 0


# Counts seen fewer times than this are pure noise in a printed table
# (they are still in the --json output, and Layer 4 still uses them).
_MIN_ROUNDS_SHOWN = 1_000


def _simulate(args: argparse.Namespace):
    """Fetch or run the sim the arguments describe, deriving (or fetching)
    the charts it plays first."""
    from .sim import SimConfig, simulate

    rules = _load_rules(args)
    store = _open_store(args)
    chart = _basic_strategy(rules, store)
    deviations = None
    if args.deviations:
        print("Fetching the deviation chart (30+ min if not cached)...",
              file=sys.stderr, flush=True)
        deviations = _deviation_chart(rules, store)
    print(f"Dealing {args.rounds:,} rounds...", file=sys.stderr, flush=True)
    config = SimConfig(rules, args.rounds, args.seed, players=args.players, seat=args.seat)
    return simulate(config, chart, deviations, store)


def _describe_table(config) -> str:
    if config.players == 1:
        return "heads-up"
    return f"{config.players} players, you in seat {config.your_seat}"


# --------------------------------------------------------------------------
# bjlab session
# --------------------------------------------------------------------------

def _run_session(args: argparse.Namespace) -> int:
    from .session import (
        BetSpread,
        derive_session_stats,
        optimal_spread,
        typical_rounds_per_hour,
    )
    from .sim import SimResult

    if args.sim:
        sim = SimResult.from_dict(json.loads(Path(args.sim).read_text(encoding="utf-8")))
    else:
        sim = _simulate(args)

    if args.kelly:
        spread = optimal_spread(
            sim, args.bankroll,
            unit=args.unit or args.min_bet,
            min_bet=args.min_bet,
            max_bet=args.max_bet,
            fractional_kelly=args.kelly_fraction,
            wong_out=args.wong_out,
        )
    else:
        spread = BetSpread(_parse_spread(args.spread))

    speed = args.rounds_per_hour or typical_rounds_per_hour(sim.config.players)
    stats = derive_session_stats(sim, spread, bankroll=args.bankroll, rounds_per_hour=speed)

    title = f"{args.kelly_fraction:g} Kelly spread" if args.kelly else "Spread"
    print(f"{title} (true count -> wager):")
    keys = sorted(spread.bets)
    for i, tc in enumerate(keys):
        if i == 0 and len(keys) > 1:
            label = f"<= {tc:+d}"
        elif i == len(keys) - 1:
            label = f">= {tc:+d}"
        else:
            label = f"   {tc:+d}"
        print(f"  TC {label}  {spread.bets[tc]:>10,.2f}")
    print()
    print(f"  EV per round  {stats.ev_per_round:>12,.2f}   "
          f"({stats.advantage:+.2%} of the average bet, {stats.average_bet:,.2f})")
    print(f"  SD per round  {stats.std_per_round:>12,.2f}")
    print(f"  EV per hour   {stats.ev_per_hour:>12,.2f}   "
          f"at {stats.rounds_per_hour:.0f} rounds an hour ({_describe_table(sim.config)})")
    print(f"  SD per hour   {stats.std_per_hour:>12,.2f}")
    if stats.n0_rounds == float("inf"):
        print(f"  N0            {'--':>12}   (no edge)")
    else:
        print(f"  N0            {stats.n0_rounds:>12,.0f}   rounds "
              f"({stats.n0_hours:,.0f} hours)")
    print(f"  Risk of ruin  {stats.risk_of_ruin:>12.2%}   on a bankroll of {args.bankroll:,.2f}")
    return 0


def _parse_spread(text: str) -> dict[int, float]:
    try:
        return {int(tc): float(bet) for tc, bet in json.loads(text).items()}
    except (ValueError, AttributeError):
        raise ValueError(
            "--spread must be a JSON object of true count -> wager, "
            f'e.g. {{"1": 25, "3": 100}}; got {text!r}'
        ) from None


# --------------------------------------------------------------------------
# bjlab ui
# --------------------------------------------------------------------------

def _run_ui(args: argparse.Namespace) -> int:
    """Serve ``bjlab/ui/app.py`` with Streamlit until interrupted (Ctrl+C).

    Streamlit runs headless: otherwise its first run on a machine stops to
    ask for an email address. So opening the browser is done here, once
    the server answers.
    """
    try:
        import streamlit  # noqa: F401
    except ImportError:
        raise ValueError(
            'the UI needs Streamlit; install it with: pip install -e ".[ui]"'
        ) from None

    app = Path(__file__).parent / "ui" / "app.py"
    command = [sys.executable, "-m", "streamlit", "run", str(app),
               "--server.headless", "true",
               "--server.port", str(args.port),
               "--browser.gatherUsageStats", "false"]
    env = dict(os.environ)
    if args.cache_dir:
        env["BJLAB_CACHE_DIR"] = str(Path(args.cache_dir).resolve())

    server = subprocess.Popen(command, env=env)
    url = f"http://localhost:{args.port}"
    try:
        if not args.no_browser and _wait_until_serving(url, server):
            import webbrowser

            webbrowser.open(url)
        return server.wait()
    except KeyboardInterrupt:
        # Ctrl+C reaches the server too; let it shut down cleanly.
        return server.wait()


def _wait_until_serving(url: str, server: subprocess.Popen, timeout: float = 30.0) -> bool:
    """Poll Streamlit's health check until it answers, the server exits,
    or ``timeout`` seconds pass."""
    import time
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=1):
                return True
        except OSError:
            time.sleep(0.25)
    return False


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
