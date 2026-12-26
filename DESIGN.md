# bjlab design

This document records the architecture and the decisions behind it. It describes *why* the code is shaped the way it is; keep it current
when the design changes.

## Motivation

Commercial advantage-play software (CVCX, BJA) computes EV/hr,
variance, risk of ruin, N0, and optimal bet spreads; but it is expensive and
a black box. bjlab is the open, legible alternative: derive optimal play from
first principles, then simulate playing it under configurable conditions to
produce those same numbers, with every formula visible and documented.

Three principles drive everything:

1. **Legible math.** Every probability and formula is documented where it is
   computed (see `session/risk.py` for the template: formula, assumptions,
   reference). Reading the source should double as reading the derivation.
2. **Every layer is independently usable.** Price one hand, print a strategy
   chart, run a sim, or just plug external numbers into the bankroll
   formulas; no layer requires driving the whole stack.
3. **Fetch-or-compute everywhere.** Every artifact is a pure function of its
   inputs, so everything is cacheable by a stable key and recomputed only
   when missing. Users can always ask for a result and get it from cache or
   from a fresh computation transparently.

## The layer stack

| Layer | Package | Input | Output |
|---|---|---|---|
| core | `bjlab.core` | — | Shared vocabulary: `Rules`, `Rank`, `Hand`, `Composition`, Hi-Lo counting, `DecisionContext` |
| 1 | `bjlab.ev` | one `DecisionContext` (hand, upcard, composition, rules, spot flags) | EV of each legal action (`ActionEVs`), dealer outcome distribution |
| 2 | `bjlab.strategy` | `Rules` (+ count-shifted compositions) | `StrategyChart` (basic strategy), `DeviationChart` (index plays) |
| 3 | `bjlab.sim` | `Rules` + charts | `SimResult`: per-true-count frequency, EV, variance (Monte Carlo) |
| 4 | `bjlab.session` | `SimResult` + `BetSpread` + bankroll + speed | EV/hand, EV/hr, variance, risk of ruin, N0; reverse: optimal (Kelly) spreads |
| — | `bjlab.store` | string key | fetch-or-compute cache used by all layers |

Layers depend strictly downward (`session → sim → strategy → ev → core`);
`store` is a leaf utility importable by all. Nothing in `core` imports from a
layer.

### Layer 1: action EVs (`bjlab.ev`)

Player states form a DAG (hits only add cards; totals only grow), so action
EVs come from **memoized recursion**:

- STAND settles the hand's best total against the dealer outcome
  distribution (`ev/dealer.py`), which is itself an exact recursion over
  dealer draws from the composition (H17/S17 per rules, conditioned on "no
  dealer blackjack" in peek games).
- HIT is the composition-weighted average over next cards of
  `max(STAND, HIT)` from each successor -- doubling and splitting are gone
  once a third card is out, which is what closes the recursion.
- DOUBLE is one card + forced stand at doubled stakes.
- SPLIT: each hand keeps one pair card, is dealt one card, and is played out
  under DAS / RSA / hit-split-aces / max-hands via child `DecisionContext`s.
  A hand that pairs again resplits only if that beats playing it out.
- SURRENDER is −0.5 (early surrender is converted; see the EV frame below).

Card removal is exact at every node: the dealer's distribution is
recomputed from the composition *at each player node*, so the cards the
player draws reach the dealer's odds too. Once a hand can no longer double
or split, only `(total, soft, cards left)` matters, so that is the memo key.

**The EV frame.** In a peek game the player only ever acts when the dealer
does not have blackjack, so every EV is conditional on that. The condition
is common to all actions, so it never changes the argmax. Early surrender
happens before the peek and so is converted into the frame:
`V = (q − 0.5) / (1 − q)` with `q = P(dealer blackjack)` (−0.28 vs an ace,
not −0.5). In no-hole-card games (`peek=False`) the blackjack branch stays
in and the player loses every stake to it, doubles and splits included.

**One named approximation.** Split hands are priced independently from the
same post-split composition (Griffin's standard treatment), rather than
dealing hand two from what hand one left; the error is ~1e-4 of a bet.

**Validation.** Dealer outcome distributions and the hit EV of 16 v T both
match independent Monte Carlo within sampling error; bust rates match
published tables; the classic close calls (16 v T, 12 v 4) come out right.

**Cost.** Dealer states that are already finished bypass the memo (half of
all states); the rest are memoized process-wide up to 2^20 entries
(`dealer.MEMO_SIZE` -- a ceiling, not a reservation). One hand prices in
milliseconds to ~1 s; a whole chart in ~1 min and ~500 MB at peak, released
by `bjlab.ev.clear_caches()`.

### Layer 2: strategy charts (`bjlab.strategy`)

**Basic strategy.** A chart row is a *total*, but Layer 1 prices *hands*
(T,6 and 9,7 leave different shoes and differ in the third decimal). So
`price_cell` prices every hand that makes the cell's total with the fewest
cards possible -- two, or three for hard/soft 21 -- weights each by how many
ways it can be dealt, averages, and the chart records the argmax. SPLIT is
dropped from total rows, so a pair that cannot split reads its total row.
Rows: hard 4–21, soft 12–21, pairs A–T (hard 4 and soft 12 exist for 2,2
and A,A when out of splits).

`StrategyChart` carries each cell's `ActionEVs` as well as its action, so
fallbacks are derived, not assumed: `best_legal` takes the next-best legal
action when the chart's play is unavailable (a three-card hand cannot
double), and the renderer prints published-chart codes (`Dh`/`Ds`,
`Rh`/`Rs`/`Rp`) read off the EVs.

**Deviations.** `composition_for_true_count` gives the expected shoe at a
true count: every low card (2–6) loses `tc/40` of its fresh share, every
high card (T, A) gains it, 7–9 untouched -- the tag-balanced, first-order
maximum-entropy shift, exact in true count. Pool size defaults to the whole
shoe, so TC 0 *is* basic strategy and deviations are pure count effects.
`generate_deviations` prices the whole chart at each count on a grid
(default −5..+10), walks each cell outward from TC 0, and takes the first
change each way as a deviation. Its index is the exact crossing, found by
interpolating the EV gap between the grid counts either side, and reported
unrounded (16 v T: STAND at TC ≥ +0.65); flooring is the consumer's call.

**Validation.** The 6-deck H17/DAS/LS chart reproduces the published chart
cell for cell, fallback codes included (`tests/data/` holds a generated
copy; fast tests re-derive its closest cells live, `pytest --runslow`
regenerates all of it). Rule changes move exactly the cells they should
(S17 stops doubling 11 v A and soft 19 v 6). Every Illustrious 18 index
except insurance, and the Fab 4 surrenders, are re-derived within one count
of their published values (`--runslow`).

**Keying.** Charts are generated, labelled and cached under
`strategy_rules(rules)`: the rules with `penetration` and
`insurance_offered` reset to their defaults, since neither moves a cell.
A sim at a different penetration reuses the chart instead of re-deriving it
(a minute for basic strategy, 30+ for deviations).

**Viewing.** `library.saved_charts(store)` lists every saved chart, grouped
by ruleset (`Store.keys(prefix)` finds them; `JsonStore` reads each file's
key, since filenames are hashes). `render.py` prints a chart as text;
`html.py` draws it as a colour-coded table with each cell's EVs, and any
index plays, on hover. Both print the rows the way published charts do
(`render.display_rows`): highest total first, soft totals and pairs by
their cards (`A,7`, `T,T`), and without hard and soft 21 (nothing to
decide). Soft 12 reads `A,A`, like the pair below it: it is the row for
an A,A that cannot be split. The chart itself
still holds every row. Its five play colours were checked all-pairs with
the data-viz palette validator; no five hues pass against a dark
background, so the chart always sits on its own light card, and every
cell carries its code so colour is never the only signal.

**Hand rankings.** `ranking.rank_hands` reads a chart back as the
starting hands ranked by EV: each hand against each upcard, by the EV of
the chart's play there, and each hand over all upcards. Nothing new is
priced (the cells already carry their EVs), so it takes milliseconds and
is never cached. Every two-card hand but a natural counts once, in the
cell it reads: pairs as pairs, so there is no hard 20 (T,T is the only
one), and the rows only an unsplittable pair reaches (hard 4, soft 12)
or only three cards make (hard and soft 21) drop out. A cell's weight is
the share of all rounds in which you are dealt one of its hands against
its upcard *and get to play it* (in a peek game, the dealer has no
blackjack: the frame the EVs are in), with card removal exact; a hand's
EV is its cells averaged by that share. The chart's own approximation
carries over: a total cell's EV also counts the pair that makes the
total, played without splitting (8,8 in hard 16).
**The house edge falls out**: the shares add up to exactly the rounds no
natural settles, and with the naturals put back the ranking sums to the
EV of a round played by the chart, off the top of a fresh shoe
(`HandRanking.ev_per_round`): −0.526% for the default game, against a
published ~0.5–0.6%, and the Layer 3 sim's −0.56% ± 0.04% over 10M rounds
of a 75%-dealt shoe. It is exact where the sim is an estimate, but only
off the top: it knows nothing of penetration or the count. `bjlab
strategy`, `bjlab rank` and the UI's Strategy tab print it.

### Layer 3: simulation (`bjlab.sim`)

The exact layers can't cheaply give the *distribution of table states over
time* — how often each true count occurs under given penetration, and the
realized EV/variance there. That is measured by Monte Carlo: deal shoes, play
every hand per the Layer 2 charts with Hi-Lo counting and true-count
conversion, bucket each round by the floored true count at bet time.
`TrueCountBucket` stats are per one-unit flat bet; bet sizing is applied
later so one sim serves many spreads.

Three modules, smallest first:

- `player.py` — what the counter knows and decides. `Counter` keeps the
  Hi-Lo running count of every card the player has seen; the true count
  divides by unseen cards (the undealt shoe plus the face-down hole card).
  `Player` plays `StrategyChart.best_legal`, overridden by a
  `DeviationChart` entry when one triggers and is legal, and insures at the
  Layer 2 insurance index. The player never sees an EV.
- `round.py` — one round in casino order (deal, insurance, early
  surrender, naturals/peek, play incl. splits, dealer draws, settle) at a
  table of 1–7 seats, first base first. Every seat is dealt, played and
  counted; only the counter's seat is settled. The dealer draws whenever
  any seat is still in, so those cards count even when the counter's hand
  settled early. Its rules mirror Layer 1's so the sim plays the game the
  charts were derived for. Legality comes from
  `DecisionContext.available_actions`, as everywhere else.
- `engine.py` — the loop: reshuffle at the cut card, record each round's
  net result under the floored bet-time true count, tally mean and sample
  variance per count. `SimConfig.players` and `seat` set the table (default
  heads-up; the counter defaults to the last seat); other seats play basic
  strategy and never insure. Seeded results are cached (`sim:` + rules id,
  rounds, seed, table, and a fingerprint of the charts played).

**Validation.** Stacked-shoe tests settle every path by hand (naturals,
peek, doubles, splits incl. aces, late/early surrender, no-hole-card
blackjack, insurance, deviations). `--runslow` checks the flat-bet house
edge of the 6-deck H17/DAS/LS game (published ~0.5–0.6%), variance ~1.3
per round, an edge that climbs about 0.5% per true count, and a flat-bet
edge that other players at the table leave unchanged. Against the real
derived deviation chart (5M rounds each way, 2026-12-10): deviations and
insurance lift flat-bet EV from −0.55% to −0.42%, the gain concentrated at
the extremes (+1.55% ± 0.45% per round at TC ≥ +5, +0.35% ± 0.19% at
TC ≤ −3, nothing measurable near zero).

**Cost and noise.** ~10 µs a round per seat in pure Python: 1M rounds
heads-up ≈ 10 s. The
noise is the real constraint: per-count EV has standard error
`sqrt(var/n)`, ~1% at a count seen in 1% of a million rounds — the size of
the edge itself. Per-count numbers want 10M+ rounds.

### Layer 4: session/bankroll math (`bjlab.session`)

Combines sim buckets with a `BetSpread` (a step function of floored true
count; 0 = wong out) and table speed to produce `SessionStats`. Closed forms
used (all documented in-source with assumptions):

- Kelly fraction: `f* = EV / Var` per round (`betting.py`).
- Risk of ruin: `RoR = exp(−2·EV·B / Var)` — diffusion approximation
  (`risk.py`; reference: Schlesinger, *Blackjack Attack*).
- N0: `Var / EV²` rounds (`risk.py`).
- Overall variance across counts via the law of total variance (`stats.py`).

"Per round" is per round *observed*: a round the spread sits out (bet 0)
still takes table time. N0 is infinite and RoR is 1 for a spread with no
edge. Table speed is an input; `typical_rounds_per_hour(players)` =
`420 / (players + 1)` is the default, matching the commonly quoted speed
table (209 rounds an hour heads-up, 52 at a full table) to within a round.

The reverse direction — derive an optimal spread from bankroll + sim results
via (fractional) Kelly — lives in `betting.optimal_spread`. Per count:
`fraction · bankroll · EV/Var`, rounded down to the betting increment,
clamped to the table's min/max, and min bet (or 0 with `wong_out`) at
negative counts. Two guards against sim noise: counts with fewer than
`min_rounds` samples get no entry (`BetSpread` clamps them to the nearest
measured count), and the ramp never decreases as the count rises.

**"Layer 5" was folded into Layer 4**: rather than a separate
overall-vs-session bankroll layer, there is one bankroll and spreads are
sized session by session against it.

### Caching (`bjlab.store`)

The fetch-or-compute pattern is uniform: `store.get_or_compute(key, compute)`.
Keys are stable strings built from the inputs — `Rules.stable_id()` (a
sha256 of the sorted-JSON ruleset, 16 hex chars) anchors every key, plus
layer-specific parts (composition, hand, upcard, spot flags for Layer 1;
n_rounds/seed/chart ids for Layer 3). Stores move JSON payloads only; each
layer owns its object↔dict serialization. `JsonStore` hashes keys into
filenames (Windows forbids `:` in paths); `InMemoryStore` backs tests.

### Front ends: CLI, UI and website

None computes anything; all call the layers and share one cache.

- `cli.py` — one subcommand per layer (`ev`, `strategy`, `deviations`,
  `charts`, `rank`, `sim`, `session`), plus `ui`. `python -m bjlab` is
  the same.
- `ui/app.py` — a Streamlit page (optional `ui` extra): the sidebar holds
  every `Rules` field and the table (players, seat, speed), one tab per
  layer plus the saved-chart browser; the hand rankings sit folded away
  under the strategy chart. Streamlit re-runs the script on
  every click, so anything slow is read back from the cache. Deviation
  charts (30+ min) are derived by a background `bjlab deviations` process
  that survives page reloads. `bjlab ui` runs Streamlit headless (its first
  run otherwise stops to ask for an email address) and opens the browser
  itself once the server answers. Layer 1's memos are ~150 MB per game
  after one hand and ~1 GB after a whole chart, so the page drops them
  after pricing a hand (Streamlit's own cache keeps the answer) and
  derives basic strategy in a child `bjlab strategy` process too, which
  hands the memory back when it exits.
- `web/streamlit_app.py` — the website: the same page on Streamlit
  Community Cloud, with `hosted=True`. Community Cloud installs
  `web/requirements.txt` and runs this file from the repo root; bjlab is
  not installed there, so the file puts `src/` on the path (and on
  `PYTHONPATH`, for the child processes). The site's cache is empty after
  every reboot, so it starts from `web/cache/`: the default game's charts
  and heads-up sims, rebuilt by `web/refresh_cache.py`. Hosted, the page
  offers no deviation derivation (30–45 minutes on a shared machine).

## Conventions (important! breaking these breaks the stack)

- **EV units**: all EVs are in units of the *initial* bet. DOUBLE and SPLIT
  EVs already include the extra stake, so "optimal = max EV" holds with no
  bookkeeping, and Layers 3/4 scale by the wager directly.
- **Ranks**: `Rank.TEN` aggregates 10/J/Q/K; suits don't exist. A deck is 4
  of each of A–9 plus 16 tens. `Rank` is an IntEnum with ACE = 1.
- **True count** = running count / *exact* decks remaining (no flooring).
  Flooring happens at the consumer: `BetSpread.bet_for` floors; deviation
  indexes compare exact values.
- **Immutability in core**: `Rules`, `Hand`, `Composition`,
  `DecisionContext` are frozen dataclasses; transitions (`Hand.add`,
  `Composition.remove`) return new objects. Validation runs in
  `__post_init__` so invalid objects cannot exist.
- **Blackjack tracked separately from 21**: dealer/player two-card 21 pays
  differently, so `DealerDistribution` carries `p_blackjack` apart from
  `p_21`, and `Hand.is_blackjack` requires exactly two cards.
- **Action legality is the engine's job** (rules + spot flags), never the
  enum's or the chart's. `DecisionContext.available_actions` is the one
  place rules become permissions.
- **EVs are conditional on no dealer blackjack** in peek games (see the EV
  frame under Layer 1). Anything that needs unconditional round EVs
  (Layer 3) must account for the peek separately.
- **Compositions may be fractional.** Real shoes are whole cards; the
  count-conditioned prior is not. Everything that reads a `Composition`
  must work for both.

## Decisions log

- **2026-07-17** Restored the pre-wipe core (`types`/`rules`/`hand`) with
  fixes: `soft_total` is now a property (it was called as one but defined as
  a method, silently corrupting `best_total`/`is_soft`), `BlackjackPayout`
  casing unified, `surrender_after_split` typo fixed, `Rules` now
  auto-validates on construction.
- **2026-07-17** GPLv3 (restored from the pre-wipe repo — the license
  deletion in the environment-revamp commit looked incidental).
- **2026-07-17** src-layout + setuptools + pyproject only; `requires-python
  >= 3.11` even though dev runs 3.14, for open-source reach.
- **2026-07-17** Layer packages named by role (`ev`, `strategy`, `sim`,
  `session`) rather than `layer1..4`; the mapping is documented here and in
  each package docstring.
- **2026-07-17** Stubs raise `NotImplementedError` and carry docstrings
  specifying the planned algorithm — the spec lives in the code, not in
  chat logs. Implemented vs. planned status is tracked in CLAUDE.md.
- **2026-07-17** `composition_for_true_count` will likely need a
  float-valued sibling of `Composition` (expected compositions are
  fractional); noted in its docstring, deferred until Layer 2.
- **2026-10-23** No sibling type after all: `Composition` counts may be
  fractional, and one helper (`deck.remove_one`) defines removal for both,
  clamping a sub-one count at zero. One type keeps every layer's signatures
  honest; the cost is that "a real shoe has whole cards" is a convention the
  sim's `Shoe` must keep, not a type guarantee.
- **2026-10-23** Kept exact dealer recomputation at every player node. The
  alternative -- one dealer distribution per decision, ignoring the
  player's own hit cards -- was measured: ~2e-4 off on 16 v T, against a
  12 v 4 stand/hit margin of 6e-5, so it can flip real cells. Speed came
  instead from keeping finished dealer states out of the memo, generating
  charts upcard-major (the memo is keyed on cards left, which an upcard
  column shares), and raising the memo cap: 237 s → 55 s per chart.
- **2026-10-23** Split hands priced independently from the post-split shoe
  (Griffin). Exact sibling-hand tracking multiplies the state space for a
  ~1e-4 correction; the approximation is named in `actions._split_ev`.
- **2026-10-23** Restricted double rules (9–11, 10–11, 11) are hard totals
  only; a post-split two-card 21 is not a natural; no-hole-card games lose
  every stake to a dealer blackjack (no "original bets only" rule yet).
- **2026-10-23** Total-dependent charts are weighted averages over the
  hands that make each total, not a single representative hand. Chart rows
  extended to hard 4 and soft 12 so a pair that cannot split always has a
  row to read.
- **2026-10-23** `StrategyChart` carries per-cell `ActionEVs` alongside the
  action table, so "double, else stand" is computed rather than looked up,
  and a hand-entered chart (no EVs) still works via conventional fallbacks.
- **2026-10-23** Deviation indexes are exact interpolated crossings, not
  rounded integers, and the count prior's pool defaults to the whole shoe
  (so TC 0 = basic strategy); `decks_remaining` is a parameter for anyone
  studying depth effects, which only change how hard the player's own cards
  deplete the pool.
- **2026-10-23** Whole-chart tests are behind `pytest --runslow`; the fast
  suite checks a generated golden chart against the published one and
  re-derives a sample of cells live, so EV-math drift still fails fast.

- **2026-12-03** Layer 3 plays **heads-up** (one seat, no other players)
  with **no burn card**. Other players at the table change how many rounds
  a shoe yields at each count, so this shifts the count frequencies
  slightly; adding seats would be a `SimConfig` field.
- **2026-12-03** The simulated counter is **perfect**: exact true count
  (unseen cards, not estimated decks) compared against exact, unrounded
  deviation indexes. Real counters estimate decks and use integer indexes;
  modelling that error is future work.
- **2026-12-03** Per-count EV/variance in Layer 3 is **measured by Monte
  Carlo**, as specified, not priced exactly from Layer 2. An exact
  per-count round EV would need a whole-round calculator (Layer 1 prices a
  decision, not a round) and would still need the sim for count
  frequencies; it would remove the per-count noise. Worth revisiting.
- **2026-12-03** `simulate(deviations=None)` plays **basic strategy only**
  (the stub said it would generate deviations too). Deriving the deviation
  chart takes 30+ min, so it is opt-in (`bjlab sim --deviations`). Playing
  deviations includes insurance; basic strategy never insures.
- **2026-12-03** Insurance: `insurance_ev` (Layer 1, `3·P(ten) − 1`),
  `insurance_index` (Layer 2, exact crossing on the count-shifted shoe:
  +3.19 at six decks vs. the published +3). Even money is the same bet.
- **2026-12-03** A shoe that runs out mid-round (only at penetrations no
  casino deals) voids the round as a misdeal and reshuffles.
- **2026-12-03** Rounds the spread sits out still pass table time, i.e.
  wonging is modelled as back-counting at the same table speed, not as
  leaving and finding a fresh shoe.
- **2026-12-03** Kelly spreads are per-count, independent Kelly bets on
  the sim's measured EV/Var, with a monotone ramp and a minimum-sample
  filter (see Layer 4). Bet constraints: increment, min bet, max bet,
  wong-out. A max-spread ratio is just `max_bet = ratio · min_bet`.
- **2026-12-03** `Shoe` deals but does not count (counting is the
  player's job, and `core.counting` already imports `core.deck`).
  `GameState` was removed: the sim keeps its round state locally.

- **2026-12-10** Other players at the table (`SimConfig.players`, 1–7):
  they play basic strategy, never insure, and matter only for the cards
  they take and show. The counter sits at third base by default (sees the
  most cards before acting); `seat` moves them. Speed follows table size
  via `typical_rounds_per_hour` unless given.
- **2026-12-10** Charts are keyed on `strategy_rules(rules)`, dropping
  `penetration` and `insurance_offered` (neither moves a cell). Default
  rules keep their old keys, so existing caches stay valid.
- **2026-12-10** Charts are drawn as HTML, not matplotlib: one renderer
  serves both `bjlab charts --html` and the UI, and hover can show each
  cell's EVs. Colours: hit green, stand red, double blue, split aqua,
  surrender yellow, always on a light card (see Layer 2).
- **2026-12-10** UI on Streamlit, as an optional extra so the core package
  stays light. The simulation inputs are plain widgets, not a form:
  choosing settings shows any saved result at once, and Run computes only
  what is missing.
- **2026-12-17** Charts print the way published ones do: high totals
  first, soft hands and pairs by their cards, no hard/soft 21 rows. Text
  and HTML both, so the terminal and the page match. Soft 12 stays (as a
  second A,A row): published charts drop it, but P has no fallback code,
  so it is where an A,A that cannot be split is read.
- **2026-12-17** The website is the UI on Streamlit Community Cloud (free,
  deploys from GitHub). It ships the default game's charts and sims in
  `web/cache/` and cannot derive deviations; everything else works as
  locally. The page keeps its memory small (see Front ends): the free
  tier promises as little as ~690 MB.
- **2026-12-26** Hand rankings are a view of a chart, not a new
  artifact: `rank_hands` sorts the cells a generated chart already prices
  and weights them by exact deal probabilities, so it lives in Layer 2
  beside the renderers, costs milliseconds and is never cached. Hands
  rank by the cell they read (pairs as pairs), so each dealt hand counts
  once. Weights stay in the chart's EV frame (rounds you get to play),
  so a hand's EV is exactly the share-weighted average of its cells.
  `bjlab rank` prints them; in the UI they are a collapsed section under
  the chart, so the page looks the same until asked. The weighted sum,
  naturals added, is the chart's exact off-the-top EV per round; it is
  shown beside the chart as one line.

## Roadmap

- [x] `dealer_distribution`: exact dealer recursion (H17/S17, peek).
- [x] `action_evs`: memoized player recursion; `DecisionContext.available_actions`.
- [x] `generate_basic_strategy` + tests against published charts.
- [x] `composition_for_true_count` + `generate_deviations` + tests against
      the Illustrious 18 (all but insurance) and the Fab 4.
- [x] Insurance: `insurance_ev` in Layer 1, `insurance_index` in Layer 2,
      the decision in Layer 3.
- [x] `Shoe` + `simulate` (Monte Carlo, seeded, cached).
- [x] `derive_session_stats` + `optimal_spread` (fractional Kelly, increments).
- [x] Multi-seat tables (other players, your seat, table speed).
- [ ] Burn cards and imperfect counters (deck estimation, integer
      indexes) in the sim.
- [ ] Exact per-count round EV (would de-noise Layer 3's per-count stats).
- [ ] Chart/data plotting (matplotlib): EV-vs-count curves per cell are
      already one `price_cell` call per count.
- [x] CLI: `bjlab ev`, `bjlab strategy`, `bjlab deviations`.
- [x] CLI: `bjlab sim`, `bjlab session`.
- [x] Saved-chart browser (`bjlab charts`, HTML charts) and the browser UI
      (`bjlab ui`).
- [x] Starting hands ranked by EV, per upcard and overall (`bjlab rank`;
      under the chart in the UI).
- [x] Website (`web/`, Streamlit Community Cloud).
