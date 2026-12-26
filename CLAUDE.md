# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`bjlab` is an open-source blackjack advantage-play simulator: derive optimal
play from first principles (per-action EVs, basic strategy, count deviations),
then simulate play to produce EV/hr, variance, risk of ruin, N0, and optimal
bet spreads. **DESIGN.md is the source of truth for the architecture and the
decisions log — read it before changing structure, and keep it updated when
design conclusions are reached.**

## Commands

```powershell
.venv\Scripts\Activate.ps1        # activate the local Python 3.14 venv
pip install -e ".[dev,ui]"        # editable install + pytest + Streamlit (canonical setup)
pytest                            # fast suite (~10 s; the UI tests skip without Streamlit)
pytest --runslow                  # + whole-chart regeneration and the I18 (~5 min)
pytest tests/test_hand.py::test_hard_and_soft_totals   # run one test
bjlab ev --hand A,7 --upcard 6    # price one hand (Layer 1)
bjlab strategy                    # basic-strategy chart; ~1 min first time, then cached
bjlab deviations                  # Hi-Lo index plays; 30+ min first time, then cached
bjlab charts                      # list saved charts; `bjlab charts 1 --html c.html`
bjlab rank                        # starting hands ranked by EV; --by-upcard per upcard
bjlab sim --rounds 1000000 --json sim.json             # Layer 3, ~10 s per 1M rounds per seat
bjlab session --sim sim.json --bankroll 10000 --kelly  # Layer 4
bjlab ui                          # Streamlit UI in the browser
python web/refresh_cache.py       # rebuild the website's starting cache (web/cache/)
```

`python -m bjlab ...` is the same as `bjlab ...`.

Charts cache to `~/.bjlab/cache` (`--cache-dir`, `--no-cache`). If the EV
math changes on purpose, refresh the golden chart with
`bjlab strategy --no-cache --json tests/data/basic_6d_h17_das_ls.json`.

Dependencies are declared in `pyproject.toml` (numpy/scipy/matplotlib; pytest
under the `[dev]` extra). `requirements.txt` is just a pinned snapshot of the
dev venv. No linter/formatter is configured yet.

## Architecture

src-layout package; layers depend strictly downward
(`session -> sim -> strategy -> ev -> core`); `store` is a leaf usable by all;
nothing in `core` imports from a layer. See DESIGN.md for the per-layer
algorithms and the conventions that must not be broken (EV units are the
initial bet; `Rank.TEN` aggregates T/J/Q/K; true count is exact, flooring
happens at consumers; core types are frozen dataclasses validated in
`__post_init__`; blackjack is tracked separately from 21; action legality is
the engine's job).

- `src/bjlab/core/` — shared vocabulary: `types` (Action, Rank), `rules`
  (frozen `Rules` + `stable_id()` cache key), `hand`, `deck` (`Composition`,
  `Shoe`), `counting` (Hi-Lo), `state` (`DecisionContext`)
- `src/bjlab/ev/` — Layer 1: dealer outcome distribution + per-action EVs
- `src/bjlab/strategy/` — Layer 2: basic strategy + deviation charts;
  `ranking.py` reads a chart back as starting hands ranked by EV (a view,
  never cached)
- `src/bjlab/sim/` — Layer 3: Monte Carlo shoe simulation
- `src/bjlab/session/` — Layer 4: bet spreads, Kelly, risk of ruin, N0
- `src/bjlab/store/` — fetch-or-compute cache (`InMemoryStore`, `JsonStore`)
- `src/bjlab/cli.py` — argparse CLI (`bjlab` console script)
- `src/bjlab/ui/app.py` — Streamlit UI; a front end like the CLI (calls
  every layer, computes nothing itself). Streamlit is the optional `ui`
  extra.
- `web/` — the website: `streamlit_app.py` runs the UI on Streamlit
  Community Cloud (bjlab from `src/`, not installed), `requirements.txt`
  is what the host installs, `cache/` is what the site starts with.
  Refresh `web/cache/` (`python web/refresh_cache.py`) after changing the
  EV math, the sim, or `Rules`; a UI test fails when those files go
  stale.

**Everything is implemented and tested**: `core` (incl. `Shoe`), `store`,
Layer 1 (`dealer_distribution`, `action_evs`, `insurance_ev`), Layer 2
(`generate_basic_strategy`, `generate_deviations`, `insurance_index`,
text/HTML rendering, `saved_charts`, `rank_hands`), Layer 3 (`simulate`: `player.py`
counts and decides, `round.py` deals and settles one round at a table of
1–7 seats, `engine.py` loops and buckets), Layer 4
(`derive_session_stats`, `optimal_spread`, `kelly_fraction`,
`risk_of_ruin`, `n0`, `typical_rounds_per_hour`), every CLI command, and
the UI. Open items and the
modelling simplifications (heads-up, perfect counter, Monte Carlo
per-count EVs) are in DESIGN.md's decisions log and roadmap. Keep new
math documented in-source (see `session/risk.py` for the template).

Layer 1 is the hot path: `ev/dealer.py:_draw` and `ev/actions.py` run on
raw count tuples with process-wide `lru_cache` memos. Charts are generated
upcard-major to keep those memos warm -- keep that ordering if you touch
`strategy/basic.py:price_chart`.

## Conventions for changes

- Tests mirror modules (`tests/test_<module>.py`); every implemented behavior
  gets a test, and stubs have tests asserting `NotImplementedError` — replace
  those when implementing. Layer 2 output is validated against the
  published basic-strategy chart and the Illustrious 18; Layer 3 round
  settlement with stacked shoes (`Shoe.stacked`) and the flat-bet house
  edge. Anything taking more than a few seconds is marked
  `@pytest.mark.slow`; sim tests use the golden chart in `tests/data/`
  rather than deriving one. UI tests drive `ui/app.py` headlessly with
  Streamlit's `AppTest` against a temp cache (`BJLAB_CACHE_DIR`).
- Keep files ASCII/UTF-8. README.md is read by pip as the package
  description, so it must stay clean UTF-8 (this broke the build once —
  avoid writing files via PowerShell redirection, which emits UTF-16 by
  default).
- License is GPL-3.0-only; `requires-python >= 3.11` even though dev runs
  3.14.
