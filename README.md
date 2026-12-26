# bjlab

**New:** try it in browser at
[card-counting-calculator.streamlit.app](https://card-counting-calculator.streamlit.app),
no install needed.

Blackjack card counting simulator. Derive optimal play, then simulate counting to get
EV/hr, variance, risk of ruin, N0, and optimal bet spreads.

These tools exist, but are expensive and don't give a good sense of the underlying math.
The goals of this project are as follows:

- Legible math - exact probabilities for hands computed and documented.
- Each layer independently usable - calculate optimal play for a single hand, generate a basic
strategy chart, or run a full sim.
- Recompute only when missing - strategy and deviation outputs are functions of the
  rules/deck composition, so past outputs are cached.

## The layer stack

| Layer | Package | Purpose |
|---|---|---|
| core | `bjlab.core` | Shared vocabulary: `Rules`, `Rank`, `Hand`, `Composition`, counting, `DecisionContext` |
| 1 | `bjlab.ev` | EV of each action/optimal action for a given hand vs a given upcard, with a given deck composition |
| 2 | `bjlab.strategy` | Given a ruleset, generate basic strategy chart and deviations chart |
| 3 | `bjlab.sim` | Playing those charts through - calculate prevalence of each true count and EV there |
| 4 | `bjlab.session` | Given a bet spread, speed, and bankroll, compute EV/hr, variance, risk of ruin, N0, optimal (Kelly) spreads |
| - | `bjlab.store` | Fetch-or-compute cache keyed by `Rules.stable_id()` + inputs |

## Install

```bash
git clone https://github.com/jackringel/bjlab
cd bjlab
pip install -e ".[dev]"        # or ".[dev,ui]" for the browser UI
```

Requires Python 3.11+.

## Quickstart

```python
from bjlab import Rules, Hand, Rank, Composition
from bjlab.core.counting import running_count, true_count
from bjlab.session import kelly_fraction, risk_of_ruin, n0, BetSpread

# Immutable table rules, validated on construction, with a stable cache id.
rules = Rules(n_decks=6, dealer_hits_soft_17=True, das=True)
rules.stable_id()              # 'a1b2...' cache key for derived artifacts

# Hand math.
h = Hand.from_cards([Rank.ACE, Rank.SIX])
h.best_total                   # 17 (soft)
h.add(Rank.TEN).best_total     # 17 (hard now)

# Card-removal-aware compositions.
comp = Composition.from_decks(6).remove(Rank.TEN)
comp.p(Rank.TEN)               # 95/311

# Counting.
rc = running_count([Rank.TWO, Rank.FIVE, Rank.TEN])   # +1
tc = true_count(rc, comp)

# Bankroll math (plug in numbers from any source).
spread = BetSpread({0: 0, 1: 25, 2: 50, 4: 100})      # wong out below TC 1
spread.bet_for(3.2)            # 50
kelly_fraction(0.01, 1.3)      # f* = EV/Var
risk_of_ruin(10_000, 5, 13_000)   # exp(-2*EV*B/Var)
n0(5, 13_000)                  # Var/EV^2 rounds to overcome one sigma

# Layer 1: exact EV of every action for one decision.
from bjlab import DecisionContext
from bjlab.ev import action_evs
hand = Hand.from_cards([Rank.TEN, Rank.SIX])
shoe = Composition.from_decks(6).remove(Rank.TEN).remove(Rank.SIX).remove(Rank.TEN)
evs = action_evs(DecisionContext(hand=hand, upcard=Rank.TEN, composition=shoe, rules=rules))
evs.optimal                    # Action.SURRENDER (hit -0.535, stand -0.541)

# Layer 2: why does the chart say what it says?
from bjlab.strategy import price_cell, cell_deviations
price_cell("soft", 18, Rank.TWO, rules)       # the EVs behind "double, else stand"
cell_deviations("hard", 16, Rank.TEN, Rules(late_surrender=False), range(-1, 3))
# -> STAND at TC >= +0.65 (the famous "16 v T at 0")
from bjlab.strategy import generate_basic_strategy, rank_hands
ranking = rank_hands(generate_basic_strategy(rules))   # ~1 min: every starting hand, best first
ranking.rows[0], ranking.rows[-1]             # T,T (+0.65 a bet) ... hard 16 (-0.37)
ranking.ev_per_round                          # -0.00526: the house edge, exact, off the top

# Layer 3: play the chart through shoes, bucketed by true count.
from bjlab.sim import SimConfig, simulate
from bjlab.store import JsonStore
store = JsonStore()                           # ~/.bjlab/cache
sim = simulate(SimConfig(rules, n_rounds=1_000_000, seed=0), store=store)
sim.ev_per_round                              # flat-bet edge, about -0.5%

# Layer 4: what a spread is worth, or the Kelly spread for a bankroll.
from bjlab.session import derive_session_stats, optimal_spread
spread = optimal_spread(sim, 10_000, unit=10, max_bet=200, fractional_kelly=0.5)
stats = derive_session_stats(sim, spread, bankroll=10_000, rounds_per_hour=100)
stats.ev_per_hour, stats.risk_of_ruin, stats.n0_hours
```

## CLI

```bash
bjlab --help
bjlab ev --hand A,7 --upcard 6       # Layer 1: every action's EV, best first
bjlab strategy                       # Layer 2: basic strategy and its exact house edge (~1 min, then cached)
bjlab deviations                     # Layer 2: Hi-Lo index plays (slow, then cached)
bjlab rank                           # Layer 2: starting hands ranked by EV
bjlab rank --by-upcard               #   ...each hand against each upcard
bjlab sim --rounds 1000000 --json sim.json     # Layer 3: EV and frequency by true count
bjlab session --sim sim.json --bankroll 10000 --spread '{"0": 0, "1": 10, "2": 40, "4": 100}'
bjlab session --sim sim.json --bankroll 10000 --kelly --min-bet 10 --max-bet 200
bjlab sim --players 5 --seat 3                 # a table of five, you in the middle
bjlab charts                                   # every chart saved so far
bjlab charts 1 --html chart.html               # one of them as a colour-coded page
```

Every command takes `--rules rules.json` (any subset of `Rules` fields)
and `--decks N`. `sim` and `session` play basic strategy unless given
`--deviations` (which derives the deviation chart first, 30+ min the
first time). Per-count numbers are Monte Carlo estimates: for a spread you
would actually bet, simulate 10M+ rounds.

`python -m bjlab ...` works the same as `bjlab ...`.

## Browser UI

```bash
pip install -e ".[ui]"
bjlab ui
```

Opens a page with the game rules and table (players, seat, speed) in the
sidebar and one tab per layer: find a hand's EV, see the strategy chart
(hover a cell for its EVs) with its exact house edge and the starting
hands ranked by EV, run a simulation, turn it into EV/hr and risk of
ruin for your own spread or a Kelly one, and browse saved charts. The
same page runs online at the link above.

## Testing

```bash
pytest                               # fast suite, ~10 seconds
pytest --runslow                     # + whole-chart regeneration and the Illustrious 18
pytest tests/test_hand.py::test_hard_and_soft_totals   # one test
```

Basic strategy is validated against the published chart, deviations against the Illustrious 18 and Fab 4, and the simulator against the
game's published house edge.


> **Status: all four layers working.** The exact EV engine prices any hand
> against any upcard; basic strategy derived from it reproduces the
> published 6-deck H17 chart, and Hi-Lo deviations derived
> from it land within one count of every Illustrious 18 index. The shoe
> simulator plays those charts and reproduces the game's published house
> edge; the session layer turns its per-count results into EV/hr, risk of
> ruin, N0 and Kelly bet spreads. See [DESIGN.md](DESIGN.md) for the
> architecture, the modelling decisions, and the roadmap.


## License

GPL-3.0 - see [LICENSE](LICENSE).
