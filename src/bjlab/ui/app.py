"""bjlab in the browser: every layer behind a form.

Launched by ``bjlab ui`` (``streamlit run`` on this file). The sidebar
holds the game (``Rules``) and the table (players, seat, speed); each tab
is one layer of the stack:

    Hand EV        Layer 1   price one hand
    Strategy       Layer 2   basic strategy and deviations for the game,
                             and the starting hands ranked by EV
    Simulation     Layer 3   play shoes: frequency and EV by true count
    Bankroll       Layer 4   your spread, or a Kelly spread -> EV/hr, risk, N0
    Saved charts   every chart generated so far

The UI computes nothing itself: every number comes from the same functions
the CLI calls, and everything lands in the same cache (``~/.bjlab/cache``,
or ``$BJLAB_CACHE_DIR``). Streamlit re-runs this script top to bottom on
every click, so anything slow is fetched from that cache when it can be.

Memory: Layer 1's memos hold ~150 MB per game after pricing one hand and
~1 GB after a whole chart, too much for a small host to carry between
clicks. So the page drops them after each hand, and derives charts in a
child process (``bjlab strategy``, ``bjlab deviations``), which hands all
of it back when it exits.

The website (``web/streamlit_app.py``) runs this same page with
``hosted=True``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from bjlab.core import Action, Composition, DecisionContext, Hand, Rank, Rules
from bjlab.ev import action_evs, clear_caches
from bjlab.session import (
    BetSpread,
    derive_session_stats,
    optimal_spread,
    typical_rounds_per_hour,
)
from bjlab.sim import SimConfig, SimResult, sim_key, simulate
from bjlab.store import JsonStore
from bjlab.strategy import (
    DeviationChart,
    HandRanking,
    StrategyChart,
    basic_strategy_key,
    chart_html,
    describe_ev_per_round,
    describe_rules,
    deviations_key,
    insurance_index,
    rank_hands,
    saved_charts,
)
from bjlab.strategy.deviations import DEFAULT_TRUE_COUNTS
from bjlab.strategy.render import UPCARD_LABELS, row_label, upcard_label

# Counts seen fewer times than this are noise in a table or chart (as in
# `bjlab sim`); Layer 4 still uses them.
MIN_ROUNDS_SHOWN = 1_000

# Single-series marks use the first slot of the data-viz palette.
SERIES_BLUE = "#2a78d6"


def main(store: JsonStore | None = None, *, hosted: bool = False) -> None:
    """``hosted``: running as the public website, where nothing may run for
    half an hour in the background."""
    st.set_page_config(
        page_title="Card Counting Calculator", layout="wide", initial_sidebar_state="expanded"
    )
    store = store or open_store()

    rules = game_sidebar()
    table = table_sidebar()

    st.title("Card Counting Calculator")
    st.caption(describe_rules(rules) + f", {rules.penetration:.0%} penetration")
    hand_tab, strategy_tab, sim_tab, bankroll_tab, saved_tab = st.tabs(
        ["Hand EV", "Strategy", "Simulation", "Bankroll", "Saved charts"]
    )
    with hand_tab:
        hand_ev_tab(rules)
    with strategy_tab:
        strategy_tab_body(rules, store, hosted)
    with sim_tab:
        sim = simulation_tab(rules, table, store)
    with bankroll_tab:
        bankroll_tab_body(sim, table)
    with saved_tab:
        saved_charts_tab(store)


def open_store() -> JsonStore:
    """The cache ``bjlab ui --cache-dir`` named (``$BJLAB_CACHE_DIR``), else
    the default one."""
    return JsonStore(os.environ.get("BJLAB_CACHE_DIR") or None)


# --------------------------------------------------------------------------
# Sidebar: the game and the table
# --------------------------------------------------------------------------

_DOUBLE_RULES = {
    "Any two cards": "ANY_TWO",
    "9, 10, 11 only": "NINE_TEN_ELEVEN",
    "10, 11 only": "TEN_ELEVEN",
    "11 only": "ELEVEN_ONLY",
}


def game_sidebar() -> Rules:
    sb = st.sidebar
    sb.header("Game")
    n_decks = sb.select_slider("Decks", options=[1, 2, 4, 5, 6, 8], value=6)
    penetration = sb.slider(
        "Penetration (% dealt before the shuffle)", 50, 95, 75, step=1,
        help="Only matters to the simulation; strategy charts don't depend on it.",
    )
    soft_17 = sb.radio("Dealer on soft 17", ["Hits (H17)", "Stands (S17)"], horizontal=True)
    surrender = sb.radio("Surrender", ["Late", "Early", "None"], horizontal=True)
    double_rule = sb.selectbox("Double on", list(_DOUBLE_RULES))
    das = sb.checkbox("Double after split", value=True)
    max_hands = sb.select_slider("Most hands from splitting", options=[1, 2, 3, 4], value=4)
    rsa = sb.checkbox("Resplit aces", value=False)
    hit_split_aces = sb.checkbox("Hit split aces", value=False)
    surrender_after_split = sb.checkbox("Surrender after split", value=False)
    payout = sb.radio("Blackjack pays", ["3:2", "6:5"], horizontal=True)
    peek = sb.checkbox(
        "Dealer peeks for blackjack", value=True,
        help="Off: European no-hole card, dealer blackjack takes doubles/splits too",
    )
    insurance = sb.checkbox("Insurance offered", value=True)

    return Rules(
        n_decks=n_decks,
        penetration=penetration / 100,
        dealer_hits_soft_17=soft_17.startswith("Hits"),
        das=das,
        rsa=rsa,
        late_surrender=surrender == "Late",
        early_surrender=surrender == "Early",
        double_rule=_DOUBLE_RULES[double_rule],
        max_hands_after_splits=max_hands,
        hit_split_aces=hit_split_aces,
        surrender_after_split=surrender_after_split,
        blackjack_payout="3_TO_2" if payout == "3:2" else "6_TO_5",
        peek=peek,
        insurance_offered=insurance,
    )


def table_sidebar() -> dict:
    """Who is at the table and how fast it deals: ``players``, ``seat``,
    ``rounds_per_hour``."""
    sb = st.sidebar
    sb.header("Table")
    players = sb.slider("Players, you included", 1, 7, 1)
    seat = players
    if players > 1:
        seat = sb.slider(
            "Your seat (1 = first base, acts first)", 1, players, players,
            help="Later seats see more cards before acting.",
        )
    # The default follows the table size; Streamlit resets it whenever the
    # number of players changes.
    rounds_per_hour = sb.number_input(
        "Rounds per hour", min_value=10, max_value=400,
        value=round(typical_rounds_per_hour(players)), step=5,
        help="Default: 420 / (players + 1).",
    )
    return {"players": players, "seat": seat, "rounds_per_hour": float(rounds_per_hour)}


# --------------------------------------------------------------------------
# Layer 1: one hand
# --------------------------------------------------------------------------

def hand_ev_tab(rules: Rules) -> None:
    st.subheader("Find hand EV")
    st.caption(
        "EV of every legal action per initial bet."
        + (" Conditional on the dealer not having blackjack." if rules.peek else "")
    )
    left, right, _ = st.columns([2, 1, 3])
    cards_text = left.text_input("Your cards", "A,7", help="Comma-separated: A, 2-9, T/10/J/Q/K")
    upcard_text = right.selectbox("Dealer shows", UPCARD_LABELS, index=UPCARD_LABELS.index("9"))

    try:
        hand = Hand(tuple(Rank.from_str(card) for card in cards_text.split(",")))
        if hand.n_cards < 2:
            raise ValueError("a hand needs at least two cards")
        upcard = Rank.from_str(upcard_text)
        ranked = _ranked_evs(hand, upcard, rules)
    except ValueError as error:
        st.warning(str(error))
        return

    best, best_ev = ranked[0]
    st.markdown(f"**Best play: {best.value.lower()}** ({best_ev:+.4f} per initial bet)")
    st.dataframe(
        [{"Action": action.value.lower(), "EV": ev, "vs best": ev - best_ev}
         for action, ev in ranked],
        hide_index=True,
        width="content",
        column_config={
            "EV": st.column_config.NumberColumn(format="%+.4f"),
            "vs best": st.column_config.NumberColumn(format="%+.4f"),
        },
    )


@st.cache_data(max_entries=1_000, show_spinner=False)
def _ranked_evs(hand: Hand, upcard: Rank, rules: Rules) -> list[tuple[Action, float]]:
    """Every legal action's EV, best first. Kept by Streamlit across reruns,
    so Layer 1's memos can go."""
    evs = action_evs(_decision(hand, upcard, rules))
    clear_caches()
    return sorted(evs.as_dict().items(), key=lambda item: item[1], reverse=True)


def _decision(hand: Hand, upcard: Rank, rules: Rules) -> DecisionContext:
    """The decision ``hand`` faces against ``upcard`` off a fresh shoe."""
    composition = Composition.from_decks(rules.n_decks)
    for card in (*hand.cards, upcard):
        composition = composition.remove(card)
    return DecisionContext(hand=hand, upcard=upcard, composition=composition, rules=rules)


# --------------------------------------------------------------------------
# Layer 2: charts
# --------------------------------------------------------------------------

def strategy_tab_body(rules: Rules, store: JsonStore, hosted: bool) -> None:
    chart = _cached_basic_strategy(rules, store)
    deviations = _cached_deviations(rules, store)

    if chart is None:
        st.info("No basic-strategy chart for this game yet. Deriving one takes "
                "about a minute; it is saved for next time.")
        if st.button("Derive basic strategy", type="primary"):
            with st.spinner("Pricing every cell of the chart..."):
                _derive_basic_strategy(rules, store)
            st.rerun()
    else:
        st.html(chart_html(chart, deviations))
        ranking = rank_hands(chart)
        st.caption(describe_ev_per_round(ranking.ev_per_round)
                   + " The Simulation tab measures it by dealing shoes.")
        hand_ranking(ranking)

    st.subheader("Deviations")
    if deviations is not None:
        st.caption(f"Insurance: take it at TC >= {insurance_index(rules):+.2f}.")
        st.dataframe(_deviation_rows(deviations), hide_index=True, width="content")
    elif hosted:
        st.info("No deviation chart for this game here: deriving one takes 30-45 "
                "minutes, so this site only has the default game's. To get one for "
                "this game, run `bjlab deviations` on your own machine.")
    else:
        deviations_job(rules, store)


def hand_ranking(ranking: HandRanking) -> None:
    """The chart read back as starting hands ranked by EV, folded away
    until asked for."""
    with st.expander("Starting hands ranked by EV"):
        by_upcard = st.radio(
            "Rank", ["By hand", "By hand and dealer upcard"], horizontal=True,
            label_visibility="collapsed",
        ) != "By hand"
        peek = ranking.rules.peek
        st.caption(
            "EV of the chart's play per initial bet"
            + ("" if by_upcard else ", averaged over the upcards by how often you play "
               "the hand against each")
            + ("; conditional on no dealer blackjack. " if peek else ". ")
            + "Share of rounds: how often you are dealt the hand"
            + (" and get to play it. " if peek else ". ")
            + "Pairs are ranked as pairs (T,T is the only hard 20); naturals are not ranked."
        )
        st.dataframe(
            _ranking_rows(ranking, by_upcard), hide_index=True, width="content",
            column_config={
                "EV": st.column_config.NumberColumn(format="%+.4f"),
                "Share of rounds": st.column_config.NumberColumn(format="percent"),
            },
        )


def _ranking_rows(ranking: HandRanking, by_upcard: bool) -> list[dict]:
    if not by_upcard:
        return [
            {"Rank": i, "Hand": row_label(row.kind, row.total),
             "EV": row.ev, "Share of rounds": row.share}
            for i, row in enumerate(ranking.rows, start=1)
        ]
    rows = []
    for i, cell in enumerate(ranking.cells, start=1):
        kind, total, upcard = cell.key
        rows.append({
            "Rank": i,
            "Hand": row_label(kind, total),
            "Dealer shows": upcard_label(upcard),
            "Play": cell.action.value.lower(),
            "EV": cell.ev,
            "Share of rounds": cell.share,
        })
    return rows


def deviations_job(rules: Rules, store: JsonStore) -> None:
    """Deviation charts take 30+ minutes, too long to hold a page open for,
    so they are derived by `bjlab deviations` in a separate process that
    survives this page reloading. The chart shows up here once it is saved."""
    jobs = st.session_state.setdefault("deviation_jobs", {})
    job_id = rules.stable_id()
    job = jobs.get(job_id)

    if job is not None and job["process"].poll() is None:
        st.info("Deriving deviations in the background (30-45 minutes; one full "
                "chart per true count). They appear here when done.")
        log = Path(job["log"])
        if log.exists():
            st.code(log.read_text(encoding="utf-8", errors="replace")[-400:] or "starting...")
        st.button("Check again")
        return
    if job is not None and job["process"].returncode != 0:
        st.error(f"The deviation run failed; see {job['log']}.")

    st.info("No deviation chart for this game yet. Deriving one takes 30-45 minutes "
            "in the background; you can keep using the rest of the app.")
    if st.button("Derive deviations"):
        jobs[job_id] = _start_deviation_job(rules, store)
        st.rerun()


def _start_deviation_job(rules: Rules, store: JsonStore) -> dict:
    log_path = store.root / "jobs" / f"deviations-{rules.stable_id()}.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            _cli_command("deviations", rules, store), stdout=log, stderr=subprocess.STDOUT
        )
    return {"process": process, "log": str(log_path)}


def _derive_basic_strategy(rules: Rules, store: JsonStore) -> StrategyChart:
    """Derives and saves the chart with ``bjlab strategy`` in a child
    process, and waits for it."""
    done = subprocess.run(_cli_command("strategy", rules, store), capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"bjlab strategy failed:\n{done.stderr[-2000:]}")
    return _cached_basic_strategy(rules, store)


def _cli_command(command: str, rules: Rules, store: JsonStore) -> list[str]:
    """``bjlab <command>`` for this game and cache, to run as a child
    process. The rules go to a file under the cache's ``jobs/``."""
    jobs_dir = store.root / "jobs"
    jobs_dir.mkdir(exist_ok=True)
    rules_path = jobs_dir / f"rules-{rules.stable_id()}.json"
    rules_path.write_text(json.dumps(rules.to_dict()), encoding="utf-8")
    return [sys.executable, "-m", "bjlab.cli", command,
            "--rules", str(rules_path), "--cache-dir", str(store.root)]


def _cached_basic_strategy(rules: Rules, store: JsonStore) -> StrategyChart | None:
    payload = store.get(basic_strategy_key(rules))
    return None if payload is None else StrategyChart.from_dict(payload)


def _cached_deviations(rules: Rules, store: JsonStore) -> DeviationChart | None:
    payload = store.get(deviations_key(rules, DEFAULT_TRUE_COUNTS, None))
    return None if payload is None else DeviationChart.from_dict(payload)


def _deviation_rows(chart: DeviationChart) -> list[dict]:
    rows = []
    for d in chart.deviations:
        kind, total, upcard = d.key
        rows.append({
            "Hand": f"{row_label(kind, total)} v {upcard_label(upcard)}",
            "Play": d.action.value.lower(),
            "When": f"TC {'>=' if d.direction == 'at_or_above' else '<='} {d.index:+.1f}",
            "Otherwise": d.basic_action.value.lower(),
        })
    return rows


# --------------------------------------------------------------------------
# Layer 3: simulation
# --------------------------------------------------------------------------

_ROUND_CHOICES = {"100k": 100_000, "1M": 1_000_000, "3M": 3_000_000, "10M": 10_000_000}


def simulation_tab(rules: Rules, table: dict, store: JsonStore) -> SimResult | None:
    """Returns the sim the form describes if it has been run (now or in an
    earlier session), for the Bankroll tab."""
    chart = _cached_basic_strategy(rules, store)
    deviations = _cached_deviations(rules, store)

    # Not a form: changing a setting shows that setting's saved result at
    # once, and Run computes only what is missing.
    with st.container(border=True):
        left, middle, right = st.columns(3)
        rounds_label = left.select_slider("Rounds", options=list(_ROUND_CHOICES), value="1M")
        seed = middle.number_input("Seed", min_value=0, value=0, step=1,
                                   help="Same seed, same result (and cached).")
        play_deviations = right.checkbox(
            "Play deviations and insurance", value=False, disabled=deviations is None,
            help="Needs the deviation chart for this game (Strategy tab).",
        )
        # The label stays fixed: Streamlit tells widgets apart by label, so a
        # button whose label changed with the round count would lose its click.
        run = st.button("Run", type="primary")
        st.caption("About 10 s per million rounds per player at the table; "
                   "10M rounds or more for reliable per-count numbers.")
    n_rounds = _ROUND_CHOICES[rounds_label]

    config = SimConfig(
        rules, n_rounds, int(seed), players=table["players"], seat=table["seat"]
    )
    played = deviations if play_deviations else None

    if run:
        if chart is None:
            with st.spinner("Deriving basic strategy first (about a minute)..."):
                chart = _derive_basic_strategy(rules, store)
        with st.spinner(f"Dealing {n_rounds:,} rounds..."):
            simulate(config, chart, played, store)

    # Show whatever is cached for these settings -- just run, or from before.
    if chart is None:
        st.info("Run a simulation to see how often each true count comes up "
                "and what it is worth.")
        return None
    payload = store.get(sim_key(config, chart, played))
    if payload is None:
        st.info("Not run yet for these settings.")
        return None
    sim = SimResult.from_dict(payload)
    show_sim(sim)
    return sim


def show_sim(sim: SimResult) -> None:
    shown = [b for b in sim.buckets if b.n_rounds >= MIN_ROUNDS_SHOWN]
    st.metric("Flat-bet EV per round", f"{sim.ev_per_round:+.4%}",
              help="Betting one unit every round. The game's base edge.")
    frame = pd.DataFrame({
        "True count": [b.true_count for b in shown],
        "Share of rounds": [b.frequency for b in shown],
        "EV per round": [b.ev_per_round for b in shown],
        "Standard error": [b.ev_standard_error for b in shown],
        "SD per round": [b.var_per_round ** 0.5 for b in shown],
        "Rounds": [b.n_rounds for b in shown],
    })
    frame["low"] = frame["EV per round"] - frame["Standard error"]
    frame["high"] = frame["EV per round"] + frame["Standard error"]

    left, right = st.columns(2)
    with left:
        st.markdown("**How often each true count comes up**")
        st.altair_chart(_frequency_chart(frame), width="stretch")
    with right:
        st.markdown("**EV per round at each true count**")
        st.altair_chart(_ev_chart(frame), width="stretch")

    st.dataframe(
        frame.drop(columns=["low", "high"]),
        hide_index=True,
        width="content",
        column_config={
            "Share of rounds": st.column_config.NumberColumn(format="percent"),
            "EV per round": st.column_config.NumberColumn(format="%+.4f"),
            "Standard error": st.column_config.NumberColumn(format="%.4f"),
            "SD per round": st.column_config.NumberColumn(format="%.3f"),
            "Rounds": st.column_config.NumberColumn(format="%d"),
        },
    )
    hidden = len(sim.buckets) - len(shown)
    if hidden:
        st.caption(f"{hidden} rarer counts (under {MIN_ROUNDS_SHOWN:,} rounds each) "
                   "not shown, still used in Bankroll tab")


def _frequency_chart(frame: pd.DataFrame) -> alt.Chart:
    return alt.Chart(frame).mark_bar(
        color=SERIES_BLUE, cornerRadiusTopLeft=4, cornerRadiusTopRight=4
    ).encode(
        x=alt.X("True count:O", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("Share of rounds:Q", axis=alt.Axis(format="%")),
        tooltip=[
            "True count",
            alt.Tooltip("Share of rounds:Q", format=".2%"),
            alt.Tooltip("Rounds:Q", format=","),
        ],
    ).properties(height=260)


def _ev_chart(frame: pd.DataFrame) -> alt.LayerChart:
    base = alt.Chart(frame).encode(x=alt.X("True count:O", axis=alt.Axis(labelAngle=0)))
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#898781").encode(y="y:Q")
    error = base.mark_rule(color=SERIES_BLUE, strokeWidth=2).encode(
        y=alt.Y("low:Q", title="EV per round", axis=alt.Axis(format="+.1%")),
        y2="high:Q",
    )
    points = base.mark_point(color=SERIES_BLUE, filled=True, size=64).encode(
        y="EV per round:Q",
        tooltip=[
            "True count",
            alt.Tooltip("EV per round:Q", format="+.3%"),
            alt.Tooltip("Standard error:Q", format=".3%"),
            alt.Tooltip("Rounds:Q", format=","),
        ],
    )
    return (zero + error + points).properties(height=260)


# --------------------------------------------------------------------------
# Layer 4: bankroll
# --------------------------------------------------------------------------

_DEFAULT_SPREAD = pd.DataFrame(
    {"True count": [0, 1, 2, 3, 4, 5], "Bet": [10.0, 20.0, 40.0, 60.0, 80.0, 100.0]}
)


def bankroll_tab_body(sim: SimResult | None, table: dict) -> None:
    if sim is None:
        st.info("Run a simulation first (Simulation tab): the bankroll math "
                "works from its per-count results.")
        return

    left, right, _ = st.columns([1, 2, 2])
    bankroll = left.number_input("Bankroll", min_value=1.0, value=10_000.0, step=1_000.0)
    mode = right.radio("Bet spread", ["Kelly (derive one)", "My own spread"], horizontal=True)

    try:
        if mode.startswith("Kelly"):
            spread = _kelly_spread(sim, bankroll)
        else:
            spread = _own_spread()
        stats = derive_session_stats(
            sim, spread, bankroll=bankroll, rounds_per_hour=table["rounds_per_hour"]
        )
    except ValueError as error:
        st.warning(str(error))
        return

    st.divider()
    cols = st.columns(4)
    cols[0].metric("EV per hour", f"{stats.ev_per_hour:,.2f}",
                   help=f"At {stats.rounds_per_hour:.0f} rounds an hour (sidebar).")
    cols[1].metric("SD per hour", f"{stats.std_per_hour:,.2f}")
    cols[2].metric("Risk of ruin", f"{stats.risk_of_ruin:.2%}",
                   help="Chance of losing the whole bankroll at this spread without resizing.")
    cols[3].metric(
        "N0", "--" if stats.n0_rounds == float("inf") else f"{stats.n0_hours:,.0f} h",
        help="Hours until expected win equals one standard deviation.",
    )
    cols = st.columns(4)
    cols[0].metric("Edge", f"{stats.advantage:+.2%}", help="EV as a share of the average bet.")
    cols[1].metric("Average bet", f"{stats.average_bet:,.2f}")
    cols[2].metric("EV per round", f"{stats.ev_per_round:,.3f}")
    cols[3].metric("SD per round", f"{stats.std_per_round:,.2f}")

    if mode.startswith("Kelly"):
        st.markdown("**Kelly spread**")
        st.dataframe(
            [{"True count": _spread_label(spread, tc), "Bet": bet}
             for tc, bet in sorted(spread.bets.items())],
            hide_index=True, width="content",
            column_config={"Bet": st.column_config.NumberColumn(format="%.2f")},
        )


def _kelly_spread(sim: SimResult, bankroll: float) -> BetSpread:
    cols = st.columns(5)
    unit = cols[0].number_input("Bet increment", min_value=1.0, value=5.0, step=1.0)
    min_bet = cols[1].number_input("Table minimum", min_value=1.0, value=10.0, step=5.0)
    max_bet = cols[2].number_input("Maximum bet (0 = none)", min_value=0.0, value=0.0, step=25.0)
    fraction = cols[3].slider("Kelly fraction", 0.1, 1.0, 0.5, step=0.05,
                              help="Half Kelly: a quarter of the variance, 3/4 of the growth.")
    wong_out = cols[4].checkbox("Sit out bad counts", value=False,
                                help="Bet nothing, instead of the minimum, at negative counts.")
    return optimal_spread(
        sim, bankroll,
        unit=unit, min_bet=min_bet, max_bet=max_bet or None,
        fractional_kelly=fraction, wong_out=wong_out,
    )


def _own_spread() -> BetSpread:
    st.caption("One row per true count, first/last rows also cover all lower/higher "
               "counts, a bet of 0 sits the round out.")
    edited = st.data_editor(
        _DEFAULT_SPREAD, num_rows="dynamic", hide_index=True, width="content",
        column_config={
            "True count": st.column_config.NumberColumn(step=1, required=True),
            "Bet": st.column_config.NumberColumn(min_value=0.0, required=True),
        },
    )
    rows = edited.dropna()
    return BetSpread({int(tc): float(bet) for tc, bet in zip(rows["True count"], rows["Bet"])})


def _spread_label(spread: BetSpread, tc: int) -> str:
    keys = sorted(spread.bets)
    if tc == keys[0] and len(keys) > 1:
        return f"<= {tc:+d}"
    if tc == keys[-1]:
        return f">= {tc:+d}"
    return f"{tc:+d}"


# --------------------------------------------------------------------------
# Saved charts
# --------------------------------------------------------------------------

def saved_charts_tab(store: JsonStore) -> None:
    saved = saved_charts(store)
    if not saved:
        st.info("Nothing saved yet: charts appear here once derived (Strategy tab, "
                "or `bjlab strategy` in a terminal).")
        return
    choice = st.selectbox(
        f"{len(saved)} saved game{'s' if len(saved) != 1 else ''}",
        range(len(saved)), format_func=lambda i: saved[i].description,
    )
    entry = saved[choice]
    deviations = entry.deviations[0] if entry.deviations else None
    if entry.basic is not None:
        st.html(chart_html(entry.basic, deviations))
    if deviations is not None:
        st.markdown("**Deviations**")
        st.dataframe(_deviation_rows(deviations), hide_index=True, width="content")


if __name__ == "__main__":
    main()
